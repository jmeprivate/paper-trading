# Paquete 1 — `comun.py` y limpieza

## Paso 0: limpieza (solo dentro de `paper-trading/`)
Borrar: `motor.py`, `servidor.py`, `test_motor.py`, `test_servidor.py`, `test_mercado.py`,
`README.md`, la carpeta `web/`, la carpeta `__pycache__/` y todos los `*.sqlite`. No borrar
`especificacion/`.

## Ficheros
Crear `comun.py` y `test_comun.py`. Nada más.

## Contenido exacto de `comun.py`

```python
from __future__ import annotations
import math
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation

UTC = timezone.utc
CENTIMO = Decimal("0.01")
MAX_EDAD_SEGUNDOS = 1200          # 20 minutos
FUENTE_YAHOO = "Yahoo Finance (API no documentada)"

class ErrorValidacion(Exception): ...   # dato del usuario incorrecto -> HTTP 400
class ErrorMercado(Exception): ...      # fuente de datos no disponible -> HTTP 503
```

### `a_decimal(valor: object) -> Decimal`
1. `bool` → `TypeError("Tipo no admitido para número: bool")` (comprobar antes que `int`).
2. `float` → `TypeError("float no permitido para dinero o cantidades")`.
3. `Decimal` → se usa tal cual; `int` → `Decimal(valor)`.
4. `str` → `Decimal(valor.strip())`; si lanza `InvalidOperation` →
   `ErrorValidacion(f"Número no válido: «{valor}»")`.
5. Cualquier otro tipo → `TypeError(f"Tipo no admitido para número: {type(valor).__name__}")`.
6. Si el resultado no es finito (`NaN`, `Infinity`) → `ErrorValidacion(f"Número no válido: «{valor}»")`.

### `centimos(valor: Decimal) -> Decimal`
`valor.quantize(CENTIMO, rounding=ROUND_HALF_UP)`.

### Fechas
- `ahora_utc() -> datetime`: `datetime.now(UTC).replace(microsecond=0)`.
- `iso(momento: datetime) -> str`: `momento.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")`.
  Si `momento.tzinfo is None` → `ValueError("Fecha sin zona horaria")`.
- `desde_iso(texto: str) -> datetime`: `datetime.strptime(texto, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)`.

### `texto_numero(valor: Decimal, min_decimales: int = 2) -> str` (formato español)
1. Si `valor.as_tuple().exponent > -min_decimales` (o es `'F'`/`'n'`): 
   `valor = valor.quantize(Decimal(1).scaleb(-min_decimales), rounding=ROUND_HALF_UP)`.
2. `s = format(valor, "f")`. `signo = "-"` si `s` empieza por `-` **y** `valor != 0`; si no `""`.
3. Quitar el `-`; `entero, _, decimales = s.partition(".")`.
4. Agrupar `entero` de 3 en 3 desde la derecha con `.`.
5. Devolver `signo + entero_agrupado + ("," + decimales if decimales else "")`.

### `texto_eur(valor: Decimal) -> str`
`texto_numero(centimos(valor)) + " EUR"`.

### `Cotizacion`
```python
@dataclass(frozen=True)
class Cotizacion:
    simbolo: str        # tal como se pidió, en mayúsculas: "SAN.MC", "^IBEX", "EURUSD=X"
    nombre: str
    precio: Decimal     # en `divisa` (GBp ya convertido a GBP)
    divisa: str         # "EUR", "USD", "GBP", ... o "desconocida"
    tipo: str           # instrumentType de Yahoo: "EQUITY", "INDEX", "CURRENCY", "ETF", ...
    fecha: datetime     # hora del precio (regularMarketTime), con tz UTC
    abierto: bool       # sesión regular abierta en el momento de la consulta
    fuente: str = FUENTE_YAHOO
```
`__post_init__`: si `precio` no es `Decimal` o `precio <= 0` → `ValueError("Precio no válido")`;
si `fecha.tzinfo is None` → `ValueError("Fecha sin zona horaria")`.

### Funciones de antigüedad
- `edad_segundos(cot: Cotizacion, ahora: datetime) -> int`: `int((ahora - cot.fecha).total_seconds())`.
- `minutos_arriba(segundos: int) -> int`: `math.ceil(segundos / 60)` (1201 → 21; 1260 → 21).
- `estado_dato(cot: Cotizacion | None, ahora: datetime) -> str`:
  `None` → `"no_disponible"`; `not cot.abierto` → `"cerrado"`;
  `edad < -60` o `edad > MAX_EDAD_SEGUNDOS` → `"retrasado"`; si no → `"en_hora"`.

### `a_json(obj)` (prepara cualquier resultado para `json.dumps`)
Recursivo: `Decimal` → `format(obj, "f")`; `datetime` → `iso(obj)`; `dict` → mismo dict con
valores convertidos; `list`/`tuple` → `list`; el resto sin cambios.

## Criterios de aceptación (`test_comun.py`)
| Caso | Entrada | Esperado |
|---|---|---|
| C1 | `a_decimal(1.5)` | `TypeError` |
| C2 | `a_decimal(True)` | `TypeError` |
| C3 | `a_decimal("4.50")` | `Decimal("4.50")` |
| C4 | `a_decimal("abc")` | `ErrorValidacion`, mensaje `Número no válido: «abc»` |
| C5 | `a_decimal("NaN")` | `ErrorValidacion` |
| C6 | `centimos(Decimal("2.505"))` | `Decimal("2.51")` (no 2.50) |
| C7 | `texto_numero(Decimal("1234567.5"))` | `"1.234.567,50"` |
| C8 | `texto_numero(Decimal("-0.5"))` | `"-0,50"` |
| C9 | `texto_numero(Decimal("4.1234"))` | `"4,1234"` |
| C10 | `texto_numero(Decimal("999"))` | `"999,00"` |
| C11 | `texto_numero(Decimal("-0.00"))` | `"0,00"` |
| C12 | `texto_eur(Decimal("100000"))` | `"100.000,00 EUR"` |
| C13 | `iso(T0)` | `"2026-12-08T15:00:00Z"`; `desde_iso` de eso `== T0` |
| C14 | `minutos_arriba(1201)`, `minutos_arriba(1200)` | `21`, `20` |
| C15 | `estado_dato` con cot abierta, fecha `T0-1200s`, ahora `T0` | `"en_hora"` |
| C16 | ídem con fecha `T0-1201s` | `"retrasado"` |
| C17 | ídem con `abierto=False` | `"cerrado"`; con `None` → `"no_disponible"` |
| C18 | `a_json({"a": Decimal("1.50"), "b": [T0]})` | `{"a": "1.50", "b": ["2026-12-08T15:00:00Z"]}` |
| C19 | `Cotizacion(..., precio=Decimal("0"), ...)` | `ValueError` |
