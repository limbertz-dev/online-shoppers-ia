# Online Shoppers IA

Solución de inteligencia artificial que predice si una sesión de navegación en una tienda online **termina en compra**. Incluye:

- El entrenamiento del modelo siguiendo **CRISP-ML(Q)**, en un notebook de Jupyter.
- Un **backend**: servicio de IA con FastAPI, API REST protegida con **JWT** y documentada con Swagger.
- Una base de datos **PostgreSQL**.
- Un **frontend** independiente que consume todos los endpoints.

Trabajo final · SIS-352

## Arquitectura

```
Jupyter (EDA + pruebas) ──config_modelo.json──► backend/  Servicio de IA (FastAPI, puerto 8000)
                                                  ▲   │
                         API REST + JWT (Bearer)  │   ▼
                         CORS: solo el frontend   │   PostgreSQL: usuario · lote_carga ·
                                                  │   registro · modelo
frontend/  Aplicación web (puerto 5500) ──────────┘
```

**Backend y frontend son dos proyectos independientes:** cada uno tiene su propio servidor y se comunican solo por la API REST.

1. El usuario inicia sesión → `POST /auth/login` devuelve un JWT, que viaja en cada petición como `Authorization: Bearer <token>`.
2. El admin sube un CSV → el backend lo revisa **fila por fila contra la BD**. Las filas inválidas y las duplicadas se cuentan y no se cargan; solo las nuevas se guardan en la tabla `registro` con su resultado **REAL**. Todo queda en la BD, no en archivos.
3. `POST /retrain` entrena una nueva versión con **todos los registros que tienen resultado REAL**: filas de CSV y predicciones validadas a mano. Usa el algoritmo, los hiperparámetros y el criterio de umbral del notebook, y guarda sus métricas en `modelo`.
4. `POST /predict` usa el modelo activo y guarda la sesión como **una fila más de `registro`** con el resultado **IA**.
5. `PATCH /predictions/{id}/real` guarda el resultado **REAL** que ingresa el usuario a mano. Desde ese momento esa fila se usa en el próximo reentrenamiento.

### Carga de un CSV

Cada fila se clasifica así:

| Tipo | Cuándo | ¿Se carga? |
|---|---|---|
| Inválida | Valor vacío, texto en un campo numérico, negativo, fuera de rango, mes o tipo de visitante desconocido, sin valor de compra | No, se cuenta y se muestra con su motivo |
| Duplicada | Su huella, un md5 de las 17 variables y el valor real, ya está en la BD o se repite en el mismo archivo | No, se cuenta y se muestra |
| Nueva | El resto | Sí |

Respuesta de ejemplo: *«Se enviaron 200 filas para carga. Se cargaron exitosamente 120 filas. 30 filas no fueron cargadas por duplicidad. 50 filas eran inválidas.»*

## Dataset y modelo

- **Dataset:** [Online Shoppers Purchasing Intention](https://www.kaggle.com/datasets/imakash3011/online-shoppers-purchasing-intention-dataset): 12 330 sesiones, 17 variables, objetivo `Revenue` (15,5 % compras).
- **Nombres en español:** las columnas se traducen al cargarlas (por ejemplo `PageValues` → `valor_pagina`, `Revenue` → `compra`). El notebook, la base de datos, la API y la web usan los mismos nombres. `POST /training-data` acepta el CSV original (en inglés) o uno con columnas en español.
- **Problema:** clasificación binaria supervisada.
- **Métrica:** Recall(compra) ≥ 70 % como requisito, F2 como métrica principal y ROC-AUC de apoyo.
- **Modelos comparados:** Regresión Logística, Árbol de Decisión, KNN, Random Forest y XGBoost.
- **Preprocesamiento:** las variables numéricas se escalan con StandardScaler. Las categóricas sin orden, como mes, tipo de visitante, sistema operativo, navegador, región y tipo de tráfico, se convierten con **one-hot**: una columna 0/1 por categoría, porque un código 3 no es mayor que un código 2. El modelo ve 73 columnas.
- **Modelo elegido:** XGBoost, con umbral 0,48.

| Recall (compra) | Precision | F1 | F2 | ROC-AUC |
|---|---|---|---|---|
| 0,872 | 0,532 | 0,661 | 0,773 | 0,939 |

## Cómo ejecutarlo

Requisitos: PostgreSQL 16 (usuario `postgres`, contraseña `postgres`, puerto 5432), Python 3.13 y, opcionalmente, DBeaver para ver las tablas.

```bash
# 0. Configuración
copy .env.example .env             # Linux/Mac: cp .env.example .env  (cambie JWT_SECRET)

# 1. Base de datos (crea tablas, procedimientos y usuarios demo con db/schema.sql)
psql -U postgres -c "CREATE DATABASE online_shoppers"
psql -U postgres -d online_shoppers -f db/schema.sql

# 2. Backend: servicio de IA
python -m venv .venv
.venv\Scripts\activate             # Linux/Mac: source .venv/bin/activate
pip install -r backend/requirements.txt
cd backend
uvicorn main:app --port 8000

# 3. Frontend (en otra terminal)
cd frontend
python -m http.server 5500
```

- Frontend: http://localhost:5500
- Swagger del backend: http://localhost:8000/docs (botón **Authorize** para usar el token)
- **DBeaver:** Nueva conexión → PostgreSQL → `localhost:5432`, base `online_shoppers`, usuario `postgres` / `postgres`. En *Schemas → public* están las 4 tablas; clic derecho en `public` → **Ver diagrama** muestra las relaciones. El script también se puede ejecutar desde DBeaver (abrir `db/schema.sql` → *Ejecutar script*, Alt+X).

**Usuarios de demostración:**

| Usuario | Contraseña | Rol |
|---|---|---|
| `admin` | `admin123` | Todo |
| `analista` | `analista123` | Predecir y consultar |

**Primer uso:** inicie sesión como `admin`, suba `data/examen/1_carga_inicial_60pct.csv` en **Datos de entrenamiento** y pulse **Reentrenar**. Con eso ya se puede predecir.

**Archivos de demostración** en `data/examen/`, generados con `python data/examen/generar_csv_examen.py`:

| Archivo | Filas | Resultado esperado |
|---|---|---|
| `1_carga_inicial_60pct.csv` | 7 323 | todas nuevas |
| `2_carga_incremental_10pct.csv` | 1 233 | todas nuevas; al subirlo otra vez, todas duplicadas |
| `3_lote_200_120nuevas_30dup_50inv.csv` | 200 | 120 nuevas, 30 duplicadas, 50 inválidas |

Consultas para DBeaver: `db/consultas_demo.sql`. Para empezar con la tabla vacía, vuelva a ejecutar `db/schema.sql`.

**Notebook:** `pip install -r requirements-notebook.txt` y abrir `notebooks/01_crispmlq_online_shoppers.ipynb`.

**Dataset de prueba:** `data/online_shoppers_intention_mini.csv` tiene 1 500 sesiones con la misma proporción de compras (15,5 %). Al subirlo con "Borrar antes las filas cargadas desde CSV" y reentrenar, se borran las filas de CSV anteriores, pero se conservan las predicciones validadas a mano; el modelo se entrena con el CSV pequeño más esas predicciones: menos datos, métricas algo más bajas. Sirve para ver que el reentrenamiento usa los datos de la base.

## Pruebas automáticas

```bash
pip install -r backend/requirements-test.txt
python -m pytest backend/tests -q
```

No necesitan la base de datos. Comprueban:

- **Carga** (`test_carga.py`): traducción de columnas, duplicadas dentro del archivo y contra la BD, cada tipo de fila inválida con su motivo, huella estable y mensaje de la consigna.
- **Seguridad** (`test_seguridad.py`): 401 sin token, con token falso, firmado con otra clave o vencido, 403 para el rol analista, CORS con PATCH y 409 si ya hay un reentrenamiento en curso.
- **Umbral y columnas** (`test_umbral.py`): el umbral elegido siempre cumple Recall ≥ 70 % y las categóricas sin orden van a one-hot.

## Endpoints

| Método | Ruta | Descripción | Acceso |
|---|---|---|---|
| POST | `/auth/login` | Iniciar sesión y obtener el JWT | público |
| GET | `/auth/me` | Usuario del token | token |
| POST | `/predict` | Enviar datos de una sesión y obtener la predicción; se guarda como una fila de `registro` | token |
| PATCH | `/predictions/{id}/real` | Registrar el resultado REAL de una predicción | token |
| GET | `/predictions` | Historial de predicciones: datos enviados, resultado IA y resultado REAL | token |
| GET | `/metrics` | Métricas del modelo activo | token |
| GET | `/metrics/history` | Métricas de todas las versiones | token |
| POST | `/retrain` | Reentrenar con todos los registros que tienen REAL; 409 si ya hay uno en curso | admin |
| POST | `/training-data` | Enviar un CSV: se revisa fila por fila contra la BD | admin |
| GET | `/records/summary` | Conteo de registros: total, de CSV, de predicciones, validadas y listos para entrenar | token |
| GET | `/health` | Estado del servicio | público |

Documento Swagger exportado: [`docs/openapi.json`](docs/openapi.json). Se regenera con `python backend/exportar_openapi.py`.

## Seguridad

- **JWT (HS256):** se firma con `JWT_SECRET` y vence a los `JWT_MINUTOS`. Sin token o con un token inválido o vencido, la API responde **401**.
- **Autorización por rol:** `/retrain` y `/training-data` exigen el rol `admin`; si no lo tiene, la API responde **403**.
- **Contraseñas:** se guardan como hash PBKDF2-SHA256 con sal, en la tabla `usuario`.
- **CORS:** solo los orígenes listados en `CORS_ORIGINS` (`.env`) pueden consumir la API desde el navegador.
- Los secretos van en `.env`, que no se sube al repositorio. En el repositorio solo está `.env.example`.

## Estructura

```
notebooks/   Notebook CRISP-ML(Q): EDA, preparación, comparación de modelos, evaluación
data/        Dataset original
backend/     Servicio de IA (main, auth, pipeline, train, schemas, db) y configuración del modelo
frontend/    Aplicación web independiente (HTML, CSS, JavaScript, config.js)
db/          schema.sql (script de generación) y diagrama de la base de datos
docs/        Documento CRISP-ML(Q) (PDF), Swagger (openapi.json) y capturas
```

## Ramas

| Rama | Contenido |
|---|---|
| `main` | Versión entregada |
| `develop` | Integración |
| `feature/ciencia-datos` | Notebook y modelo |
| `feature/api` | Backend: servicio de IA |
| `feature/frontend` | Aplicación web |
| `feature/examen-final` | Tabla única `registro` con IA y REAL, carga contra la BD, valor real, one-hot y candado de reentrenamiento |

Cada característica se integró a `develop` mediante un pull request, y `develop` se integró a `main` de la misma forma.

## Base de datos

![Diagrama de base de datos](db/diagrama_bd.png)

Script de generación: [`db/schema.sql`](db/schema.sql).
