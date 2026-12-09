"""Genera los CSV de la demostración a partir del dataset original.

1_carga_inicial_60pct.csv          60 % estratificado del dataset
2_carga_incremental_10pct.csv      otro 10 %, sin filas que ya estén en el 60 %
3_lote_200_120nuevas_30dup_50inv.csv  120 nuevas + 30 duplicadas del 60 % + 50 inválidas

Uso: python data/examen/generar_csv_examen.py
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.model_selection import train_test_split

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ / 'backend'))
from pipeline import clasificar_carga  # noqa: E402

SALIDA = Path(__file__).resolve().parent
SEMILLA = 42

original = pd.read_csv(RAIZ / 'data' / 'online_shoppers_intention.csv')
validas, _, _ = clasificar_carga(original.copy(), set())          # misma huella que usa el backend
huella = pd.Series(validas['huella'].values, index=original.drop_duplicates().index)
original = original.loc[huella.index]                              # sin duplicados internos
original['_huella'] = huella

inicial, resto = train_test_split(original, train_size=0.60, stratify=original['Revenue'], random_state=SEMILLA)
diez, resto = train_test_split(resto, train_size=1233, stratify=resto['Revenue'], random_state=SEMILLA)
nuevas, resto = train_test_split(resto, train_size=120, stratify=resto['Revenue'], random_state=SEMILLA)
para_invalidas = resto.sample(50, random_state=SEMILLA).drop(columns='_huella').astype(object)
duplicadas = inicial.sample(30, random_state=SEMILLA)

# 50 inválidas con motivos variados
fallas = [('PageValues', None)] * 8 + [('Month', None)] * 2 + [('ExitRates', 'abc')] * 8 + \
         [('ProductRelated', 'diez')] * 2 + [('Administrative', -3)] * 6 + [('ProductRelated_Duration', -50.5)] * 4 + \
         [('BounceRates', 1.5)] * 5 + [('SpecialDay', 2)] * 3 + [('Month', 'Xyz')] * 4 + \
         [('VisitorType', 'Robot')] * 3 + [('Revenue', None)] * 3 + [('Revenue', 'quizas')] * 2
for (col, valor), idx in zip(fallas, para_invalidas.index):
    para_invalidas.at[idx, col] = valor

lote = pd.concat([nuevas.drop(columns='_huella'), duplicadas.drop(columns='_huella'), para_invalidas])
lote = lote.sample(frac=1, random_state=SEMILLA)

inicial.drop(columns='_huella').to_csv(SALIDA / '1_carga_inicial_60pct.csv', index=False)
diez.drop(columns='_huella').to_csv(SALIDA / '2_carga_incremental_10pct.csv', index=False)
lote.to_csv(SALIDA / '3_lote_200_120nuevas_30dup_50inv.csv', index=False)
print(f'60 %: {len(inicial)} filas · 10 %: {len(diez)} filas · lote: {len(lote)} filas '
      f'(120 nuevas, 30 duplicadas, 50 inválidas)')
