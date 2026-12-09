# Frontend · Online Shoppers IA

Aplicación web (HTML + CSS + JavaScript) que consume el servicio de IA por API REST. Es un proyecto
independiente del backend: tiene su propio servidor y solo conoce la URL de la API (`config.js`).

## Ejecutar

```bash
cd frontend
python -m http.server 5500
```

Abrir http://localhost:5500 . El backend debe estar corriendo en la URL de `config.js`
(por defecto http://localhost:8000) y su variable `CORS_ORIGINS` debe incluir `http://localhost:5500`.

## Funciones

| Pestaña | Endpoint | Rol |
|---|---|---|
| Iniciar sesión | `POST /auth/login` (devuelve el JWT) | todos |
| Predecir | `POST /predict` y `PATCH /predictions/{id}/real` para el resultado REAL | admin, analista |
| Historial | `GET /predictions`: columnas IA y REAL, con botones para registrar o corregir el REAL | admin, analista |
| Métricas | `GET /metrics`, `GET /metrics/history`, columnas que ve el modelo tras el one-hot | admin, analista |
| Datos de entrenamiento | `POST /training-data`: enviadas, cargadas, duplicadas e inválidas, con el motivo de cada fila rechazada; `GET /records/summary` | admin |
| Reentrenar | `POST /retrain`: botón deshabilitado mientras entrena; muestra filas de CSV y validadas a mano usadas | admin |
| Al abrir la página | `GET /health` (avisa si el backend no responde) | todos |
| Al recargar con sesión | `GET /auth/me` (valida el token guardado) | admin, analista |

El token se guarda en `sessionStorage` y se envía en cada petición como `Authorization: Bearer <token>`.
Si el backend responde 401 (token vencido o inválido) se vuelve a la pantalla de inicio de sesión.
