-- =====================================================================
-- Online Shoppers IA - Script de generación de la base de datos
-- Motor: PostgreSQL 16
-- Uso:   psql -U postgres -c "CREATE DATABASE online_shoppers"
--        psql -U postgres -d online_shoppers -f db/schema.sql
--        (o abrir este archivo en DBeaver sobre la BD online_shoppers y ejecutarlo con Alt+X)
-- =====================================================================

DROP FUNCTION IF EXISTS sp_registrar_real(INTEGER, BOOLEAN, CHAR);
DROP FUNCTION IF EXISTS sp_registrar_prediccion(INTEGER, JSONB, BOOLEAN, NUMERIC);
DROP FUNCTION IF EXISTS sp_activar_modelo(INTEGER);
DROP TABLE IF EXISTS registro;
DROP TABLE IF EXISTS prediccion;
DROP TABLE IF EXISTS dato_entrenamiento;
DROP TABLE IF EXISTS modelo;
DROP TABLE IF EXISTS lote_carga;
DROP TABLE IF EXISTS usuario;

-- ---------------------------------------------------------------------
-- 1. lote_carga: cada archivo CSV enviado desde la interfaz y su resultado
-- ---------------------------------------------------------------------
CREATE TABLE lote_carga (
    id                SERIAL PRIMARY KEY,
    nombre_archivo    VARCHAR(255) NOT NULL,
    filas_recibidas   INTEGER      NOT NULL,
    filas_cargadas    INTEGER      NOT NULL,
    filas_duplicadas  INTEGER      NOT NULL DEFAULT 0,
    filas_invalidas   INTEGER      NOT NULL DEFAULT 0,
    fecha             TIMESTAMP    NOT NULL DEFAULT NOW()
);

-- ---------------------------------------------------------------------
-- 2. modelo: cada entrenamiento / reentrenamiento y sus métricas
-- ---------------------------------------------------------------------
CREATE TABLE modelo (
    id                   SERIAL PRIMARY KEY,
    version              INTEGER      NOT NULL UNIQUE,
    algoritmo            VARCHAR(50)  NOT NULL,
    hiperparametros      JSONB        NOT NULL,
    umbral               NUMERIC(4,2) NOT NULL,
    recall               NUMERIC(6,4) NOT NULL,
    precision            NUMERIC(6,4) NOT NULL,
    f1                   NUMERIC(6,4) NOT NULL,
    f2                   NUMERIC(6,4) NOT NULL,
    roc_auc              NUMERIC(6,4) NOT NULL,
    matriz_confusion     JSONB        NOT NULL,   -- {"tn":..,"fp":..,"fn":..,"tp":..}
    filas_entrenamiento  INTEGER      NOT NULL,
    filas_prueba         INTEGER      NOT NULL,
    filas_csv            INTEGER      NOT NULL DEFAULT 0,   -- filas que vinieron de cargas CSV
    filas_validadas      INTEGER      NOT NULL DEFAULT 0,   -- predicciones con valor real ingresado a mano
    segundos             NUMERIC(8,2) NOT NULL DEFAULT 0,
    ruta_archivo         VARCHAR(255) NOT NULL,
    activo               BOOLEAN      NOT NULL DEFAULT FALSE,
    fecha                TIMESTAMP    NOT NULL DEFAULT NOW()
);
-- Solo puede haber un modelo activo a la vez
CREATE UNIQUE INDEX ux_modelo_un_activo ON modelo(activo) WHERE activo;

-- ---------------------------------------------------------------------
-- 3. registro: TODAS las filas del sistema en una sola tabla
--    origen = 'carga'      -> fila de un CSV: trae compra_real, compra_ia queda vacío
--    origen = 'prediccion' -> fila enviada a /predict: la IA llena compra_ia y probabilidad_ia;
--                             el usuario ingresa después compra_real a mano
--    Se entrena con todas las filas que tienen compra_real.
-- ---------------------------------------------------------------------
CREATE TABLE registro (
    id                       SERIAL PRIMARY KEY,
    lote_id                  INTEGER       REFERENCES lote_carga(id) ON DELETE CASCADE,
    origen                   VARCHAR(10)   NOT NULL CHECK (origen IN ('carga', 'prediccion')),
    paginas_administrativas  INTEGER       NOT NULL CHECK (paginas_administrativas >= 0),
    tiempo_administrativas   NUMERIC(12,4) NOT NULL CHECK (tiempo_administrativas >= 0),
    paginas_informativas     INTEGER       NOT NULL CHECK (paginas_informativas >= 0),
    tiempo_informativas      NUMERIC(12,4) NOT NULL CHECK (tiempo_informativas >= 0),
    paginas_producto         INTEGER       NOT NULL CHECK (paginas_producto >= 0),
    tiempo_producto          NUMERIC(12,4) NOT NULL CHECK (tiempo_producto >= 0),
    tasa_rebote              NUMERIC(8,6)  NOT NULL CHECK (tasa_rebote BETWEEN 0 AND 1),
    tasa_salida              NUMERIC(8,6)  NOT NULL CHECK (tasa_salida BETWEEN 0 AND 1),
    valor_pagina             NUMERIC(12,6) NOT NULL CHECK (valor_pagina >= 0),
    dia_especial             NUMERIC(3,2)  NOT NULL CHECK (dia_especial BETWEEN 0 AND 1),
    mes                      VARCHAR(3)    NOT NULL CHECK (mes IN ('Ene','Feb','Mar','Abr','May','Jun',
                                                                   'Jul','Ago','Sep','Oct','Nov','Dic')),
    sistema_operativo        SMALLINT      NOT NULL,
    navegador                SMALLINT      NOT NULL,
    region                   SMALLINT      NOT NULL,
    tipo_trafico             SMALLINT      NOT NULL,
    tipo_visitante           VARCHAR(20)   NOT NULL CHECK (tipo_visitante IN ('Recurrente','Nuevo','Otro')),
    fin_de_semana            BOOLEAN       NOT NULL,
    compra_real              BOOLEAN,                    -- REAL: del CSV o ingresado por el usuario
    compra_ia                BOOLEAN,                    -- IA: resultado que generó el modelo
    probabilidad_ia          NUMERIC(6,4)  CHECK (probabilidad_ia BETWEEN 0 AND 1),
    modelo_id                INTEGER       REFERENCES modelo(id),
    huella                   CHAR(32),                   -- md5 de las 17 variables + compra_real (detecta duplicados)
    fecha                    TIMESTAMP     NOT NULL DEFAULT NOW(),
    fecha_real               TIMESTAMP,                  -- cuándo se registró el valor real a mano
    CHECK (origen = 'prediccion' OR compra_real IS NOT NULL)
);
CREATE INDEX ix_registro_huella ON registro(huella);
CREATE INDEX ix_registro_origen ON registro(origen);
CREATE INDEX ix_registro_lote ON registro(lote_id);

-- ---------------------------------------------------------------------
-- 4. usuario: cuentas para iniciar sesión (JWT) y su rol
--    password_hash = PBKDF2-SHA256 con sal (nunca la contraseña en texto plano)
-- ---------------------------------------------------------------------
CREATE TABLE usuario (
    id             SERIAL PRIMARY KEY,
    usuario        VARCHAR(50)  NOT NULL UNIQUE,
    password_hash  VARCHAR(255) NOT NULL,
    rol            VARCHAR(20)  NOT NULL CHECK (rol IN ('admin', 'analista')),
    activo         BOOLEAN      NOT NULL DEFAULT TRUE,
    fecha          TIMESTAMP    NOT NULL DEFAULT NOW()
);

-- Usuarios de demostración (contraseñas: admin123 y analista123)
INSERT INTO usuario (usuario, password_hash, rol) VALUES
('admin',    'pbkdf2_sha256$200000$fd8f33fbdc2b2fbb1e35b2e67eef45ca$61eca56837556988451418d146f25cafef72bf5a46bf6fe504735287e0c81fa7', 'admin'),
('analista', 'pbkdf2_sha256$200000$32b12c074f1f865bc40edf3bf9e7f2af$bc39cda4c4ee4e81b80509ebf19d2632ceb80dd63ffc3435eff8f69d42c892c2', 'analista');

-- ---------------------------------------------------------------------
-- Procedimiento: registrar una predicción como una fila más de registro
-- ---------------------------------------------------------------------
CREATE FUNCTION sp_registrar_prediccion(
    p_modelo_id    INTEGER,
    p_entrada      JSONB,
    p_resultado    BOOLEAN,
    p_probabilidad NUMERIC
) RETURNS INTEGER
LANGUAGE plpgsql AS $$
DECLARE
    v_id INTEGER;
BEGIN
    INSERT INTO registro (origen, paginas_administrativas, tiempo_administrativas, paginas_informativas,
                          tiempo_informativas, paginas_producto, tiempo_producto, tasa_rebote, tasa_salida,
                          valor_pagina, dia_especial, mes, sistema_operativo, navegador, region, tipo_trafico,
                          tipo_visitante, fin_de_semana, compra_ia, probabilidad_ia, modelo_id)
    VALUES ('prediccion',
            (p_entrada->>'paginas_administrativas')::INTEGER, (p_entrada->>'tiempo_administrativas')::NUMERIC,
            (p_entrada->>'paginas_informativas')::INTEGER,    (p_entrada->>'tiempo_informativas')::NUMERIC,
            (p_entrada->>'paginas_producto')::INTEGER,        (p_entrada->>'tiempo_producto')::NUMERIC,
            (p_entrada->>'tasa_rebote')::NUMERIC,             (p_entrada->>'tasa_salida')::NUMERIC,
            (p_entrada->>'valor_pagina')::NUMERIC,            (p_entrada->>'dia_especial')::NUMERIC,
            p_entrada->>'mes',
            (p_entrada->>'sistema_operativo')::SMALLINT,      (p_entrada->>'navegador')::SMALLINT,
            (p_entrada->>'region')::SMALLINT,                 (p_entrada->>'tipo_trafico')::SMALLINT,
            p_entrada->>'tipo_visitante',                     (p_entrada->>'fin_de_semana')::BOOLEAN,
            p_resultado, ROUND(p_probabilidad, 4), p_modelo_id)
    RETURNING id INTO v_id;
    RETURN v_id;
END;
$$;

-- ---------------------------------------------------------------------
-- Procedimiento: guardar el valor REAL de una predicción (ingresado a mano)
-- ---------------------------------------------------------------------
CREATE FUNCTION sp_registrar_real(p_id INTEGER, p_valor BOOLEAN, p_huella CHAR(32)) RETURNS VOID
LANGUAGE plpgsql AS $$
BEGIN
    UPDATE registro
       SET compra_real = p_valor, huella = p_huella, fecha_real = NOW()
     WHERE id = p_id AND origen = 'prediccion';
    IF NOT FOUND THEN
        RAISE EXCEPTION 'No existe la predicción %', p_id;
    END IF;
END;
$$;

-- ---------------------------------------------------------------------
-- Procedimiento: activar un modelo (desactiva el anterior)
-- ---------------------------------------------------------------------
CREATE FUNCTION sp_activar_modelo(p_modelo_id INTEGER) RETURNS VOID
LANGUAGE plpgsql AS $$
BEGIN
    UPDATE modelo SET activo = FALSE WHERE activo;
    UPDATE modelo SET activo = TRUE  WHERE id = p_modelo_id;
END;
$$;
