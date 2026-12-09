"""Validación de cargas CSV y construcción del pipeline del modelo.

Es el mismo procedimiento del notebook (notebooks/01_crispmlq_online_shoppers.ipynb):
- clasificar_carga(): revisa un CSV fila por fila: inválida, duplicada (contra la BD o dentro del archivo) o nueva.
- calcular_huellas(): md5 de las 17 variables + el valor real; dos filas iguales tienen la misma huella.
- construir_pipeline(): preprocesamiento + algoritmo con los hiperparámetros elegidos.
"""
import hashlib
import json
from pathlib import Path

import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.neighbors import KNeighborsClassifier
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from sklearn.tree import DecisionTreeClassifier
from xgboost import XGBClassifier

BASE = Path(__file__).resolve().parent
CONFIG = json.loads((BASE / 'config_modelo.json').read_text(encoding='utf-8'))

# Nombre original del dataset (Kaggle, en inglés) -> nombre en español que usan la BD, la API y el modelo
COLUMNAS = {
    'Administrative': 'paginas_administrativas',
    'Administrative_Duration': 'tiempo_administrativas',
    'Informational': 'paginas_informativas',
    'Informational_Duration': 'tiempo_informativas',
    'ProductRelated': 'paginas_producto',
    'ProductRelated_Duration': 'tiempo_producto',
    'BounceRates': 'tasa_rebote',
    'ExitRates': 'tasa_salida',
    'PageValues': 'valor_pagina',
    'SpecialDay': 'dia_especial',
    'Month': 'mes',
    'OperatingSystems': 'sistema_operativo',
    'Browser': 'navegador',
    'Region': 'region',
    'TrafficType': 'tipo_trafico',
    'VisitorType': 'tipo_visitante',
    'Weekend': 'fin_de_semana',
    'Revenue': 'compra',
}
NOMBRES = list(COLUMNAS.values())
OBJETIVO = 'compra'
VARIABLES = [c for c in NOMBRES if c != OBJETIVO]
CATEGORICAS = CONFIG['columnas_categoricas']            # categorías sin orden -> one-hot
NUMERICAS = CONFIG['columnas_numericas']                # cantidades reales -> escalado

# Tipos para validar cada fila (decimales con la misma escala que la columna NUMERIC de la BD)
ENTERAS = {'paginas_administrativas': 2_000_000_000, 'paginas_informativas': 2_000_000_000,
           'paginas_producto': 2_000_000_000, 'sistema_operativo': 32_767, 'navegador': 32_767,
           'region': 32_767, 'tipo_trafico': 32_767}
# (decimales, máximo que cabe en la columna NUMERIC: tiempos NUMERIC(12,4), valor_pagina NUMERIC(12,6))
DECIMALES = {'tiempo_administrativas': (4, 99_999_999.9999), 'tiempo_informativas': (4, 99_999_999.9999),
             'tiempo_producto': (4, 99_999_999.9999), 'tasa_rebote': (6, 1), 'tasa_salida': (6, 1),
             'valor_pagina': (6, 999_999.999999), 'dia_especial': (2, 1)}
CODIGOS = ['sistema_operativo', 'navegador', 'region', 'tipo_trafico']   # empiezan en 1

MESES = ['Ene', 'Feb', 'Mar', 'Abr', 'May', 'Jun', 'Jul', 'Ago', 'Sep', 'Oct', 'Nov', 'Dic']
TIPOS_VISITANTE = ['Recurrente', 'Nuevo', 'Otro']
# Valores del CSV original que se traducen al español
TRADUCCION_MESES = {'Jan': 'Ene', 'Apr': 'Abr', 'June': 'Jun', 'Aug': 'Ago', 'Dec': 'Dic'}
TRADUCCION_VISITANTES = {'Returning_Visitor': 'Recurrente', 'New_Visitor': 'Nuevo', 'Other': 'Otro'}


def a_booleano(serie: pd.Series) -> pd.Series:
    """Convierte TRUE/FALSE, true/false, 1/0 o bool a booleano (NaN si no se reconoce)."""
    mapa = {'true': True, 'false': False, '1': True, '0': False, '1.0': True, '0.0': False}
    return serie.astype(str).str.strip().str.lower().map(mapa)


def calcular_huellas(df: pd.DataFrame) -> pd.Series:
    """md5 de las 17 variables + compra (valor real), con el formato con que se guardan en la BD."""
    partes = []
    for c in VARIABLES + [OBJETIVO]:
        if c in ENTERAS:
            partes.append(df[c].astype('int64').astype(str))
        elif c in DECIMALES:
            escala = DECIMALES[c][0]
            partes.append(df[c].astype(float).map(lambda v, e=escala: f'{v:.{e}f}'))
        elif c in ('fin_de_semana', OBJETIVO):
            partes.append(df[c].astype(bool).map({True: '1', False: '0'}))
        else:
            partes.append(df[c].astype(str))
    texto = partes[0].str.cat(partes[1:], sep='|')
    return texto.map(lambda t: hashlib.md5(t.encode()).hexdigest())


def clasificar_carga(df: pd.DataFrame, huellas_bd: set):
    """Revisa un CSV fila por fila y lo compara con las huellas que ya están en la BD.

    Devuelve (nuevas, resumen, detalle):
    - nuevas: filas válidas que no existen en la BD (con su huella), listas para insertar.
    - resumen: filas_recibidas, filas_cargadas, filas_duplicadas, filas_invalidas.
    - detalle: lista de filas rechazadas con su número de línea en el CSV y el motivo.
    Acepta el CSV original de Kaggle (columnas en inglés) o uno con las columnas en español.
    """
    df = df.rename(columns=COLUMNAS)
    faltantes = [c for c in NOMBRES if c not in df.columns]
    if faltantes:
        raise ValueError(f'Faltan columnas en el CSV: {faltantes}')

    crudo = df[NOMBRES].copy()
    crudo.index = pd.RangeIndex(2, len(crudo) + 2)       # número de línea en el CSV (la 1 es el encabezado)
    datos = pd.DataFrame(index=crudo.index)
    motivo = pd.Series('', index=crudo.index)

    def marcar(condicion, texto):
        nuevo = condicion.fillna(False).astype(bool) & (motivo == '')
        motivo.loc[nuevo] = texto

    # Vacíos y texto en campos numéricos
    for c in NOMBRES:
        vacio = crudo[c].isna() | (crudo[c].astype(str).str.strip() == '')
        marcar(vacio, f'valor vacío en {c}')
    for c in list(ENTERAS) + list(DECIMALES):
        datos[c] = pd.to_numeric(crudo[c], errors='coerce')
        marcar(datos[c].isna(), f'texto en el campo numérico {c}')

    # Rangos y tipos
    for c, maximo in ENTERAS.items():
        marcar(datos[c].notna() & (datos[c] % 1 != 0), f'{c} debe ser un número entero')
        marcar(datos[c] < 0, f'valor negativo en {c}')
        marcar(datos[c] > maximo, f'valor fuera de rango en {c}')
    for c in CODIGOS:
        marcar(datos[c] < 1, f'código inválido en {c}')
    for c, (escala, maximo) in DECIMALES.items():
        marcar(datos[c] < 0, f'valor negativo en {c}')
        marcar(datos[c].round(escala) > maximo, f'{c} fuera de rango (máximo {maximo:g})')

    # Categorías
    datos['mes'] = crudo['mes'].astype(str).str.strip().replace(TRADUCCION_MESES)
    marcar(~datos['mes'].isin(MESES), 'mes desconocido')
    datos['tipo_visitante'] = crudo['tipo_visitante'].astype(str).str.strip().replace(TRADUCCION_VISITANTES)
    marcar(~datos['tipo_visitante'].isin(TIPOS_VISITANTE), 'tipo de visitante desconocido')
    datos['fin_de_semana'] = a_booleano(crudo['fin_de_semana'])
    marcar(datos['fin_de_semana'].isna(), 'fin_de_semana no es verdadero/falso')
    datos['compra'] = a_booleano(crudo['compra'])
    marcar(datos['compra'].isna(), 'sin valor real de compra')

    invalida = motivo != ''
    validas = datos.loc[~invalida, NOMBRES].copy()
    for c in ENTERAS:
        validas[c] = validas[c].astype('int64')
    for c, (escala, _) in DECIMALES.items():
        validas[c] = validas[c].astype(float).round(escala)
    validas['fin_de_semana'] = validas['fin_de_semana'].astype(bool)
    validas['compra'] = validas['compra'].astype(bool)

    # Duplicadas: la huella ya está en la BD o se repite dentro del mismo archivo
    validas['huella'] = calcular_huellas(validas) if len(validas) else pd.Series(dtype=str)
    en_bd = validas['huella'].isin(huellas_bd)
    en_archivo = validas['huella'].duplicated() & ~en_bd
    motivo.loc[en_bd[en_bd].index] = 'duplicada: ya existe en la base de datos'
    motivo.loc[en_archivo[en_archivo].index] = 'duplicada: repetida dentro del mismo archivo'
    nuevas = validas[~(en_bd | en_archivo)]

    resumen = {
        'filas_recibidas': len(crudo),
        'filas_cargadas': len(nuevas),
        'filas_duplicadas': int(en_bd.sum() + en_archivo.sum()),
        'filas_invalidas': int(invalida.sum()),
    }
    rechazadas = motivo[motivo != '']
    detalle = [{'fila': int(i), 'motivo': m} for i, m in rechazadas.head(100).items()]
    return nuevas.reset_index(drop=True), resumen, detalle


def mensaje_carga(r: dict) -> str:
    """Texto del resultado como lo pide la consigna."""
    return (f"Se enviaron {r['filas_recibidas']} filas para carga. "
            f"Se cargaron exitosamente {r['filas_cargadas']} filas. "
            f"{r['filas_duplicadas']} filas no fueron cargadas por duplicidad. "
            f"{r['filas_invalidas']} filas eran inválidas.")


def normalizar_entrada(entrada: dict) -> dict:
    """Redondea los decimales a la precisión con que se guardan en la BD. Se aplica antes de predecir,
    así el modelo usa exactamente los valores que quedan en el historial."""
    return {k: (round(float(v), DECIMALES[k][0]) if k in DECIMALES else v) for k, v in entrada.items()}


def preparar_entrada(df: pd.DataFrame) -> pd.DataFrame:
    """Deja las variables de entrada listas para el modelo (fin_de_semana como 0/1)."""
    X = df[VARIABLES].copy()
    X['fin_de_semana'] = X['fin_de_semana'].astype(int)
    return X


def construir_pipeline(peso_positivos: float) -> Pipeline:
    """Pipeline de preprocesamiento + algoritmo ganador del notebook con sus hiperparámetros.
    Numéricas: mediana + StandardScaler. Categóricas sin orden: una columna 0/1 por categoría (one-hot)."""
    preprocesador = ColumnTransformer([
        ('num', Pipeline([
            ('imputar', SimpleImputer(strategy='median')),
            ('escalar', StandardScaler()),
        ]), NUMERICAS),
        ('cat', Pipeline([
            ('imputar', SimpleImputer(strategy='most_frequent')),
            ('onehot', OneHotEncoder(handle_unknown='ignore')),
        ]), CATEGORICAS),
    ])

    rs = CONFIG['random_state']
    hp = CONFIG['hiperparametros']
    algoritmos = {
        'XGBoost': lambda: XGBClassifier(**hp, scale_pos_weight=peso_positivos, eval_metric='logloss',
                                         random_state=rs, n_jobs=-1),
        'Random Forest': lambda: RandomForestClassifier(**hp, class_weight='balanced', random_state=rs, n_jobs=-1),
        'Árbol de Decisión': lambda: DecisionTreeClassifier(**hp, class_weight='balanced', random_state=rs),
        'Regresión Logística': lambda: LogisticRegression(**hp, class_weight='balanced', max_iter=1000, random_state=rs),
        'KNN': lambda: KNeighborsClassifier(**hp),
    }
    return Pipeline([('prep', preprocesador), ('modelo', algoritmos[CONFIG['algoritmo']]())])


def columnas_del_modelo(modelo: Pipeline) -> list[str]:
    """Columnas que ve el algoritmo después del preprocesamiento (evidencia del one-hot)."""
    return [c.split('__', 1)[1] for c in modelo.named_steps['prep'].get_feature_names_out()]
