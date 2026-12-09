-- Consultas para mostrar en DBeaver durante la demostración

-- 1. Tabla de registros (vacía al empezar)
SELECT COUNT(*) AS filas FROM registro;

-- 2. Conteo por origen: carga = CSV, prediccion = enviada al modelo
SELECT origen, COUNT(*) AS filas, COUNT(compra_real) AS con_real
FROM registro GROUP BY origen;

-- 3. Predicciones con su resultado IA y REAL (la última arriba)
SELECT id, compra_ia AS ia, probabilidad_ia, compra_real AS real, fecha, fecha_real
FROM registro WHERE origen = 'prediccion' ORDER BY id DESC;

-- 4. Últimas filas de la tabla: tras una predicción aparece una fila más
SELECT id, origen, mes, tipo_visitante, valor_pagina, compra_ia AS ia, compra_real AS real, huella
FROM registro ORDER BY id DESC LIMIT 10;

-- 5. Resultado de cada carga de CSV
SELECT * FROM lote_carga ORDER BY id;

-- 6. Versiones del modelo y con qué datos se entrenó cada una
SELECT version, activo, recall, f2, umbral, filas_csv, filas_validadas, segundos, fecha
FROM modelo ORDER BY version;
