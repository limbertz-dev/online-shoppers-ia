import pandas as pd
import pytest

from pipeline import (COLUMNAS, MESES, NOMBRES, TIPOS_VISITANTE, calcular_huellas, clasificar_carga,
                      mensaje_carga, preparar_entrada)


def test_traduce_columnas_y_valores(csv_original):
    nuevas, resumen, _ = clasificar_carga(csv_original, set())
    assert list(nuevas.columns) == NOMBRES + ['huella']
    assert set(nuevas['mes']) <= set(MESES)
    assert set(nuevas['tipo_visitante']) <= set(TIPOS_VISITANTE)
    assert resumen['filas_recibidas'] == len(csv_original)


def test_acepta_columnas_en_espanol(csv_original):
    nuevas, resumen, _ = clasificar_carga(csv_original.rename(columns=COLUMNAS), set())
    assert resumen['filas_cargadas'] == len(nuevas) > 0


def test_duplicadas_dentro_del_archivo(csv_original):
    con_repetidas = pd.concat([csv_original, csv_original.head(10)], ignore_index=True)
    _, resumen, detalle = clasificar_carga(con_repetidas, set())
    assert resumen['filas_duplicadas'] >= 10
    assert any('mismo archivo' in d['motivo'] for d in detalle)


def test_duplicadas_contra_la_bd(csv_original):
    primera, _, _ = clasificar_carga(csv_original, set())
    huellas_bd = set(primera['huella'])
    nuevas, resumen, detalle = clasificar_carga(csv_original, huellas_bd)
    assert len(nuevas) == 0
    assert resumen['filas_cargadas'] == 0
    assert resumen['filas_duplicadas'] == resumen['filas_recibidas'] - resumen['filas_invalidas']
    assert all('ya existe en la base de datos' in d['motivo'] for d in detalle if 'duplicada' in d['motivo'])


def test_mezcla_nuevas_duplicadas_invalidas(csv_original):
    base, nuevas_csv = csv_original.iloc[:100], csv_original.iloc[100:]
    cargadas, _, _ = clasificar_carga(base, set())
    lote = pd.concat([nuevas_csv, base.head(20)], ignore_index=True)
    lote.loc[0, 'BounceRates'] = 3
    nuevas, r, _ = clasificar_carga(lote, set(cargadas['huella']))
    assert r['filas_invalidas'] == 1
    assert r['filas_cargadas'] + r['filas_duplicadas'] + r['filas_invalidas'] == r['filas_recibidas']
    assert r['filas_duplicadas'] >= 20


@pytest.mark.parametrize('columna, valor, motivo', [
    ('PageValues', None, 'valor vacío'),
    ('ExitRates', 'abc', 'texto en el campo numérico'),
    ('Administrative', -1, 'valor negativo'),
    ('BounceRates', 2, 'fuera de rango'),
    ('Month', 'Xyz', 'mes desconocido'),
    ('VisitorType', 'Robot', 'tipo de visitante desconocido'),
    ('Revenue', 'quizas', 'sin valor real de compra'),
    ('ProductRelated', 2.5, 'número entero'),
])
def test_filas_invalidas_no_se_cargan(csv_original, columna, valor, motivo):
    datos = csv_original.astype(object)
    datos.loc[0, columna] = valor
    nuevas, resumen, detalle = clasificar_carga(datos, set())
    assert resumen['filas_invalidas'] == 1
    assert detalle[0]['fila'] == 2 and motivo in detalle[0]['motivo']
    assert len(nuevas) == resumen['filas_cargadas']


def test_huella_estable_y_distinta(csv_original):
    nuevas, _, _ = clasificar_carga(csv_original, set())
    otra_vez = calcular_huellas(nuevas.drop(columns='huella'))
    assert (otra_vez == nuevas['huella']).all()
    cambiada = nuevas.drop(columns='huella').copy()
    cambiada.loc[0, 'compra'] = not cambiada.loc[0, 'compra']
    assert calcular_huellas(cambiada).iloc[0] != nuevas['huella'].iloc[0]


def test_mensaje_como_la_consigna():
    r = {'filas_recibidas': 200, 'filas_cargadas': 120, 'filas_duplicadas': 30, 'filas_invalidas': 50}
    assert mensaje_carga(r) == ('Se enviaron 200 filas para carga. Se cargaron exitosamente 120 filas. '
                                '30 filas no fueron cargadas por duplicidad. 50 filas eran inválidas.')


def test_falta_una_columna(csv_original):
    with pytest.raises(ValueError, match='Faltan columnas'):
        clasificar_carga(csv_original.drop(columns='PageValues'), set())


def test_preparar_entrada_sin_objetivo(csv_original):
    nuevas, _, _ = clasificar_carga(csv_original, set())
    X = preparar_entrada(nuevas)
    assert 'compra' not in X.columns
    assert X['fin_de_semana'].isin([0, 1]).all()


def test_decimales_que_no_caben_en_la_bd_son_invalidos(csv_original):
    datos = csv_original.astype(object)
    datos.loc[0, 'ProductRelated_Duration'] = 100_000_000
    datos.loc[1, 'PageValues'] = 999_999.9999999
    nuevas, resumen, detalle = clasificar_carga(datos, set())
    assert resumen['filas_invalidas'] == 2
    assert all('fuera de rango' in d['motivo'] for d in detalle[:2])


def test_normalizar_entrada_usa_la_precision_de_la_bd():
    from pipeline import normalizar_entrada
    e = normalizar_entrada({'dia_especial': 0.1234, 'tasa_rebote': 0.12345678, 'mes': 'Nov', 'region': 2})
    assert e == {'dia_especial': 0.12, 'tasa_rebote': 0.123457, 'mes': 'Nov', 'region': 2}
