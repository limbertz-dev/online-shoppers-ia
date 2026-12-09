"""Servicio de IA: API REST para predecir si una sesión de e-commerce termina en compra."""
import io
import json
import os
import threading
from pathlib import Path

import joblib
import pandas as pd
from fastapi import Depends, FastAPI, File, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from fastapi.security import OAuth2PasswordRequestForm
from starlette.concurrency import run_in_threadpool
from sqlalchemy import text

from auth import JWT_MINUTOS, autenticar, crear_token, solo_admin, usuario_actual
from db import engine
from pipeline import (OBJETIVO, VARIABLES, calcular_huellas, clasificar_carga, columnas_del_modelo,
                      mensaje_carga, normalizar_entrada, preparar_entrada)
from schemas import (CargaRespuesta, HistorialRespuesta, ModeloMetricas, PrediccionHistorial,
                     PrediccionRespuesta, ReentrenamientoRespuesta, ResumenRegistros, Salud, SesionEntrada,
                     Token, UsuarioActual, ValorReal)
from train import candado_entrenamiento, entrenar

BASE = Path(__file__).resolve().parent

app = FastAPI(
    title='Online Shoppers IA',
    version='1.0.0',
    description=(
        'Servicio de IA que predice si una sesión de navegación en una tienda online termina en **compra**.\n\n'
        'Modelo de clasificación supervisada entrenado con el dataset *Online Shoppers Purchasing Intention* '
        'siguiendo la metodología CRISP-ML(Q). Todos los registros se guardan en PostgreSQL, en la tabla '
        '`registro`: las filas de los CSV traen el resultado **REAL**; cada predicción es una fila más con el '
        'resultado **IA**, y el usuario le ingresa después el resultado **REAL**.\n\n'
        'Flujo: `POST /training-data` (subir CSV: se revisa fila por fila contra la BD) → `POST /retrain` '
        '(entrenar con toda la BD) → `POST /predict` (predecir) → `PATCH /predictions/{id}/real` (valor real) → '
        '`GET /predictions` y `GET /metrics` (consultar).\n\n'
        '**Seguridad:** todos los endpoints (salvo `/health` y `/auth/login`) exigen un JWT en el encabezado '
        '`Authorization: Bearer <token>`. El token se obtiene en `POST /auth/login`. Rol `admin`: todo; '
        'rol `analista`: predecir y consultar. En Swagger use el botón **Authorize**.'
    ),
    openapi_tags=[
        {'name': 'Autenticación', 'description': 'Inicio de sesión con JWT.'},
        {'name': 'Predicción', 'description': 'Enviar datos al modelo y consultar el historial.'},
        {'name': 'Modelo', 'description': 'Métricas de rendimiento y reentrenamiento.'},
        {'name': 'Datos', 'description': 'Carga del archivo de entrenamiento.'},
        {'name': 'Sistema', 'description': 'Estado del servicio.'},
    ],
)
# CORS: solo los orígenes del frontend definidos en .env pueden consumir la API desde el navegador
ORIGENES = [o.strip() for o in os.getenv('CORS_ORIGINS', 'http://localhost:5500,http://127.0.0.1:5500').split(',') if o.strip()]
app.add_middleware(CORSMiddleware, allow_origins=ORIGENES, allow_methods=['GET', 'POST', 'PATCH'],
                   allow_headers=['Authorization', 'Content-Type'])

_cache_modelos = {}
candado_carga = threading.Lock()   # dos cargas a la vez podrían insertar la misma fila dos veces

COLUMNAS_ENTRADA = ', '.join(VARIABLES)
DECIMALES_ENTRADA = ['tiempo_administrativas', 'tiempo_informativas', 'tiempo_producto', 'tasa_rebote',
                     'tasa_salida', 'valor_pagina', 'dia_especial']


def modelo_activo():
    """Devuelve (fila del modelo activo, pipeline cargado) o lanza 503 si no hay modelo."""
    with engine.connect() as con:
        fila = con.execute(text('SELECT id, version, umbral, ruta_archivo, fecha FROM modelo WHERE activo')).mappings().first()
    if not fila:
        raise HTTPException(503, 'No hay un modelo activo. Cargue datos con POST /training-data y ejecute POST /retrain.')
    return fila, cargar_modelo(fila)


def cargar_modelo(fila):
    """Carga (con caché) el modelo de una fila de la tabla modelo."""
    clave = (fila['id'], str(fila['fecha']))   # la fecha evita usar un modelo viejo si se reinicia la BD
    if clave not in _cache_modelos:
        _cache_modelos[clave] = joblib.load(BASE / fila['ruta_archivo'])
    return _cache_modelos[clave]


def fila_a_metricas(f) -> dict:
    return {
        'version': f['version'], 'algoritmo': f['algoritmo'], 'activo': f['activo'], 'umbral': float(f['umbral']),
        'metricas': {k: float(f[k]) for k in ['recall', 'precision', 'f1', 'f2', 'roc_auc']},
        'matriz_confusion': f['matriz_confusion'], 'hiperparametros': f['hiperparametros'],
        'filas_entrenamiento': f['filas_entrenamiento'], 'filas_prueba': f['filas_prueba'],
        'filas_csv': f['filas_csv'], 'filas_validadas': f['filas_validadas'], 'segundos': float(f['segundos']),
        'fecha': f['fecha'],
    }


def entrada_de_fila(f) -> dict:
    """Las 17 variables de una fila de registro como diccionario (números como int/float)."""
    return {c: (float(f[c]) if c in DECIMALES_ENTRADA else f[c]) for c in VARIABLES}


def resumen_registros(con) -> dict:
    f = con.execute(text("""
        SELECT COUNT(*) AS total,
               COUNT(*) FILTER (WHERE origen = 'carga') AS carga,
               COUNT(*) FILTER (WHERE origen = 'prediccion') AS prediccion,
               COUNT(*) FILTER (WHERE origen = 'prediccion' AND compra_real IS NOT NULL) AS validadas,
               COUNT(*) FILTER (WHERE compra_real IS NOT NULL) AS listas_entrenar
        FROM registro""")).mappings().first()
    return dict(f)


# ------------------------------------------------------------------ Autenticación
@app.post('/auth/login', response_model=Token, tags=['Autenticación'], summary='Iniciar sesión y obtener un JWT')
def login(form: OAuth2PasswordRequestForm = Depends()):
    """Recibe usuario y contraseña (formulario) y devuelve un JSON Web Token con vencimiento."""
    fila = autenticar(form.username, form.password)
    if not fila:
        raise HTTPException(401, 'Usuario o contraseña incorrectos.', headers={'WWW-Authenticate': 'Bearer'})
    return {'access_token': crear_token(fila['usuario'], fila['rol']), 'token_type': 'bearer',
            'expira_en_minutos': JWT_MINUTOS, 'usuario': fila['usuario'], 'rol': fila['rol']}


@app.get('/auth/me', response_model=UsuarioActual, tags=['Autenticación'], summary='Usuario del token actual')
def yo(actual: dict = Depends(usuario_actual)):
    return actual


# ------------------------------------------------------------------ Predicción
@app.post('/predict', response_model=PrediccionRespuesta, tags=['Predicción'],
          summary='Enviar datos al modelo y obtener la predicción')
def predecir(sesion: SesionEntrada, actual: dict = Depends(usuario_actual)):
    """Recibe las 17 variables de una sesión, devuelve si habrá compra y la guarda como una fila más de la
    tabla registro (resultado IA lleno, resultado REAL vacío hasta que el usuario lo ingrese)."""
    fila, modelo = modelo_activo()
    entrada = normalizar_entrada(sesion.model_dump())
    X = preparar_entrada(pd.DataFrame([entrada]))
    probabilidad = float(modelo.predict_proba(X)[0, 1])
    compra = probabilidad >= float(fila['umbral'])

    with engine.begin() as con:
        pid = con.execute(text('SELECT sp_registrar_prediccion(:m, CAST(:e AS JSONB), :r, :p)'),
                          {'m': fila['id'], 'e': json.dumps(entrada), 'r': compra, 'p': probabilidad}).scalar()
        fecha = con.execute(text('SELECT fecha FROM registro WHERE id = :id'), {'id': pid}).scalar()

    return {'id': pid, 'compra': compra, 'probabilidad': round(probabilidad, 4), 'umbral': float(fila['umbral']),
            'compra_real': None, 'modelo_version': fila['version'], 'fecha': fecha}


@app.patch('/predictions/{prediccion_id}/real', response_model=PrediccionHistorial, tags=['Predicción'],
           summary='Registrar el valor REAL de una predicción')
def registrar_real(prediccion_id: int, valor: ValorReal, actual: dict = Depends(usuario_actual)):
    """Guarda a mano el resultado real de una predicción. Desde ese momento la fila tiene IA y REAL y se usa en
    el próximo reentrenamiento. Se puede corregir llamando de nuevo."""
    with engine.begin() as con:
        f = con.execute(text(f"SELECT {COLUMNAS_ENTRADA} FROM registro WHERE id = :id AND origen = 'prediccion'"),
                        {'id': prediccion_id}).mappings().first()
        if not f:
            raise HTTPException(404, f'No existe la predicción #{prediccion_id}.')
        fila = pd.DataFrame([{**entrada_de_fila(f), OBJETIVO: valor.compra_real}])
        huella = calcular_huellas(fila).iloc[0]
        con.execute(text('SELECT sp_registrar_real(:id, :v, :h)'),
                    {'id': prediccion_id, 'v': valor.compra_real, 'h': huella})
    return obtener_prediccion(prediccion_id)


def obtener_prediccion(prediccion_id: int) -> dict:
    with engine.connect() as con:
        f = con.execute(text(f"""
            SELECT r.id, {', '.join('r.' + c for c in VARIABLES)}, r.compra_ia, r.probabilidad_ia, r.compra_real,
                   r.fecha_real, r.fecha, m.version AS modelo_version
            FROM registro r JOIN modelo m ON m.id = r.modelo_id WHERE r.id = :id"""),
            {'id': prediccion_id}).mappings().first()
    return item_historial(f)


def item_historial(f) -> dict:
    return {'id': f['id'], 'entrada': entrada_de_fila(f), 'compra': f['compra_ia'],
            'probabilidad': float(f['probabilidad_ia']), 'compra_real': f['compra_real'],
            'fecha_real': f['fecha_real'], 'modelo_version': f['modelo_version'], 'fecha': f['fecha']}


@app.get('/predictions', response_model=HistorialRespuesta, tags=['Predicción'],
         summary='Historial de predicciones previas')
def historial(limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
              actual: dict = Depends(usuario_actual)):
    """Devuelve los datos enviados, el resultado IA y el resultado REAL de cada predicción, de la más reciente
    a la más antigua."""
    with engine.connect() as con:
        total = con.execute(text("SELECT COUNT(*) FROM registro WHERE origen = 'prediccion'")).scalar()
        filas = con.execute(text(f"""
            SELECT r.id, {', '.join('r.' + c for c in VARIABLES)}, r.compra_ia, r.probabilidad_ia, r.compra_real,
                   r.fecha_real, r.fecha, m.version AS modelo_version
            FROM registro r JOIN modelo m ON m.id = r.modelo_id
            WHERE r.origen = 'prediccion'
            ORDER BY r.fecha DESC, r.id DESC LIMIT :limit OFFSET :offset"""),
            {'limit': limit, 'offset': offset}).mappings().all()
    return {'total': total, 'limit': limit, 'offset': offset, 'items': [item_historial(f) for f in filas]}


# ------------------------------------------------------------------ Modelo
@app.get('/metrics', response_model=ModeloMetricas, tags=['Modelo'],
         summary='Métricas de rendimiento del modelo activo')
def metricas(actual: dict = Depends(usuario_actual)):
    """Recall, Precision, F1, F2, ROC-AUC y matriz de confusión del modelo activo (conjunto de prueba)."""
    with engine.connect() as con:
        f = con.execute(text('SELECT * FROM modelo WHERE activo')).mappings().first()
    if not f:
        raise HTTPException(404, 'No hay un modelo activo.')
    return {**fila_a_metricas(f), 'columnas_modelo': columnas_del_modelo(cargar_modelo(f))}


@app.get('/metrics/history', response_model=list[ModeloMetricas], tags=['Modelo'],
         summary='Métricas de todas las versiones del modelo')
def metricas_historial(actual: dict = Depends(usuario_actual)):
    """Permite comparar cómo cambiaron las métricas en cada reentrenamiento."""
    with engine.connect() as con:
        filas = con.execute(text('SELECT * FROM modelo ORDER BY version DESC')).mappings().all()
    return [fila_a_metricas(f) for f in filas]


@app.post('/retrain', response_model=ReentrenamientoRespuesta, tags=['Modelo'],
          summary='Reentrenar el modelo con la información actualizada (rol admin)')
def reentrenar(actual: dict = Depends(solo_admin)):
    """Entrena una nueva versión con TODOS los registros de la BD que tienen valor real (filas de CSV +
    predicciones validadas a mano), con la configuración elegida en el notebook (algoritmo, hiperparámetros y
    criterio de umbral). Guarda sus métricas y la activa solo si cumple Recall >= 70 %.
    Si ya hay un reentrenamiento en curso responde 409."""
    if not candado_entrenamiento.acquire(blocking=False):
        raise HTTPException(409, 'Ya hay un reentrenamiento en curso. Espere a que termine.')
    try:
        return entrenar(engine)
    except ValueError as e:
        raise HTTPException(400, str(e))
    finally:
        candado_entrenamiento.release()


# ------------------------------------------------------------------ Datos
@app.post('/training-data', response_model=CargaRespuesta, tags=['Datos'],
          summary='Enviar un archivo CSV: se revisa fila por fila contra la BD (rol admin)')
async def cargar_datos(archivo: UploadFile = File(..., description='CSV con las 18 columnas del dataset '
                                                                     '(nombres originales en inglés o en español)'),
                       reemplazar: bool = Query(False, description='TRUE borra antes las filas que vinieron de CSV'),
                       actual: dict = Depends(solo_admin)):
    """Revisa cada fila del CSV y la compara con los registros de la BD:
    - **inválida** (vacíos, texto en campos numéricos, negativos, fuera de rango, categoría desconocida): no se carga;
    - **duplicada** (ya existe en la BD o se repite en el archivo): no se carga;
    - **nueva**: se guarda en la tabla registro con su resultado REAL.

    Devuelve el conteo, el mensaje y el detalle de las filas rechazadas. Todo queda en la BD, no en archivos."""
    if not archivo.filename.lower().endswith('.csv'):
        raise HTTPException(400, 'El archivo debe ser .csv')
    contenido = await archivo.read()
    # El trabajo pesado corre en un hilo aparte para no bloquear las demás peticiones
    return await run_in_threadpool(procesar_carga, contenido, archivo.filename, reemplazar)


def procesar_carga(contenido: bytes, nombre: str, reemplazar: bool) -> dict:
    try:
        df = pd.read_csv(io.BytesIO(contenido), dtype=str, skipinitialspace=True)
    except Exception as e:
        raise HTTPException(400, f'No se pudo leer el CSV: {e}')

    with candado_carga, engine.begin() as con:
        # Con "reemplazar" solo cuentan como existentes las predicciones validadas (las filas de CSV se borrarán)
        filtro = "AND origen = 'prediccion'" if reemplazar else ''
        huellas_bd = set(con.execute(text(f'SELECT huella FROM registro WHERE huella IS NOT NULL {filtro}')).scalars())
        try:
            nuevas, resumen, detalle = clasificar_carga(df, huellas_bd)
        except ValueError as e:
            raise HTTPException(400, str(e))
        if reemplazar:
            if len(nuevas) == 0:
                raise HTTPException(400, 'El CSV no tiene filas válidas nuevas; no se borraron los datos anteriores.')
            con.execute(text('DELETE FROM lote_carga'))     # borra en cascada solo las filas de CSV
        lote_id = con.execute(text("""
            INSERT INTO lote_carga (nombre_archivo, filas_recibidas, filas_cargadas, filas_duplicadas, filas_invalidas)
            VALUES (:n, :r, :c, :d, :i) RETURNING id"""),
            {'n': nombre, 'r': resumen['filas_recibidas'], 'c': resumen['filas_cargadas'],
             'd': resumen['filas_duplicadas'], 'i': resumen['filas_invalidas']}).scalar()
        if len(nuevas):
            tabla = nuevas.rename(columns={OBJETIVO: 'compra_real'})
            tabla.insert(0, 'origen', 'carga')
            tabla.insert(0, 'lote_id', lote_id)
            tabla.to_sql('registro', con, if_exists='append', index=False, method='multi', chunksize=1000)
        total = con.execute(text('SELECT COUNT(*) FROM registro')).scalar()

    return {'lote_id': lote_id, 'nombre_archivo': nombre, **resumen, 'mensaje': mensaje_carga(resumen),
            'detalle': detalle, 'total_registros': total, 'reemplazo': reemplazar}


@app.get('/records/summary', response_model=ResumenRegistros, tags=['Datos'],
         summary='Conteo de registros en la BD')
def registros(actual: dict = Depends(usuario_actual)):
    """Filas totales, de CSV, de predicciones, validadas a mano y listas para entrenar."""
    with engine.connect() as con:
        return resumen_registros(con)


# ------------------------------------------------------------------ Sistema
@app.get('/health', response_model=Salud, tags=['Sistema'], summary='Estado del servicio')
def salud():
    try:
        with engine.connect() as con:
            activo = con.execute(text('SELECT version FROM modelo WHERE activo')).scalar()
            resumen = resumen_registros(con)
        return {'api': 'ok', 'base_de_datos': 'ok', 'modelo_activo': activo, 'registros': resumen}
    except Exception:
        vacio = {'total': 0, 'carga': 0, 'prediccion': 0, 'validadas': 0, 'listas_entrenar': 0}
        return {'api': 'ok', 'base_de_datos': 'sin conexión', 'modelo_activo': None, 'registros': vacio}


@app.get('/', include_in_schema=False)
def inicio():
    return RedirectResponse('/docs')
