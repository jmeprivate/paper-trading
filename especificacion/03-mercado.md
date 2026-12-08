# Paquete 3 — `mercado.py` (adaptador Yahoo, sustituible)

> Antes de fusionar, aplicar OC1 de [06](06-revision-interfaces-y-esquema.md) (redondeo con `priceHint`).

Ficheros: `mercado.py`, `test_mercado.py`. Importa solo de `comun.py` y biblioteca estándar.
No toca la BD. Las pruebas **nunca** hacen red: siempre `Yahoo(descargar=falso, reloj=...)`.

## Interfaz del proveedor (lo que usa el servidor; cualquier sustituto debe cumplirla)
```python
cotizacion(simbolo: str) -> Cotizacion         # lanza ErrorValidacion / ErrorMercado
serie(simbolo: str, rango: str) -> Serie       # idem
cambio_eurusd() -> Cotizacion                  # cotización de "EURUSD=X" (USD por 1 EUR)
```

## Constantes y tipos
```python
URL_BASE = "https://query1.finance.yahoo.com/v8/finance/chart/"
RANGOS = {"1d": "5m", "5d": "15m", "1mo": "1d", "6mo": "1d", "1y": "1d", "5y": "1wk"}
INDICES = (("^IBEX", "IBEX 35"), ("^GSPC", "S&P 500"), ("^IXIC", "Nasdaq Composite"))
SIMBOLO_CAMBIO = "EURUSD=X"
RE_SIMBOLO = re.compile(r"^\^?[A-Z0-9][A-Z0-9.=\-]{0,19}$")
MAX_BYTES = 2_000_000

@dataclass(frozen=True)
class Serie:
    simbolo: str
    rango: str
    divisa: str
    puntos: tuple[tuple[datetime, Decimal], ...]
    cotizacion: Cotizacion
```

## `normalizar_simbolo(simbolo: object) -> str`
No `str` → `ErrorValidacion("Símbolo no válido")`. `s = simbolo.strip().upper()`; si no casa
`RE_SIMBOLO` → `ErrorValidacion(f"Símbolo no válido: «{s}»")`.

## `construir_url(simbolo: str, rango: str) -> str`
`URL_BASE + urllib.parse.quote(simbolo, safe=".-=") + f"?range={rango}&interval={RANGOS[rango]}"`.
Ejemplos: `%5EIBEX?range=1d&interval=5m`, `EURUSD=X?range=1d&interval=5m`, `AAPL?range=1mo&interval=1d`.

## `descargar_http(url: str) -> bytes` (la única función con red)
- `urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})`.
  Ninguna otra cabecera, ningún dato del usuario.
- `urlopen(req, timeout=10)`; devolver `respuesta.read(MAX_BYTES + 1)`; si longitud `> MAX_BYTES` →
  `ErrorMercado("Respuesta de Yahoo demasiado grande")`.
- `HTTPError` con código 404 → devolver `e.read(MAX_BYTES)` (el cuerpo trae el error JSON).
  Otro código → `ErrorMercado(f"Yahoo respondió con el código {e.code}")`.
- `URLError`, `TimeoutError`, `OSError` → `ErrorMercado("No se pudo conectar con Yahoo Finance")`.

## `analizar(contenido: bytes, simbolo: str, rango: str, ahora: datetime) -> Serie`
1. `datos = json.loads(contenido.decode("utf-8"), parse_float=Decimal)`; cualquier excepción →
   `ErrorMercado(f"Respuesta de Yahoo no válida para {simbolo}")`. Si `datos` no es dict o no tiene
   `"chart"` dict → el mismo error.
2. `error = chart.get("error")`: si es dict → `ErrorMercado(f"Yahoo no tiene datos de {simbolo}: {error.get('description','')}")`.
   `resultado = chart.get("result")`; si no es lista no vacía → `ErrorMercado(f"Yahoo no tiene datos de {simbolo}")`.
3. `meta = resultado[0].get("meta") or {}`.
   `precio = meta.get("regularMarketPrice")`: aceptar `Decimal` o `int` (no `bool`) y `> 0`; si no →
   `ErrorMercado(f"Respuesta de Yahoo sin precio para {simbolo}")`.
   `hora = meta.get("regularMarketTime")`: debe ser `int` → `fecha = datetime.fromtimestamp(hora, UTC)`;
   si no → `ErrorMercado(f"Respuesta de Yahoo sin hora para {simbolo}")`.
4. `divisa = meta.get("currency") or "desconocida"`. Si `divisa in ("GBp", "GBX")`: `divisor = Decimal(100)`,
   `divisa = "GBP"`; si no `divisor = Decimal(1)`. `precio = Decimal(precio) / divisor`.
5. `regular = (meta.get("currentTradingPeriod") or {}).get("regular") or {}`;
   `abierto = isinstance(start,int) and isinstance(end,int) and start <= int(ahora.timestamp()) < end`.
6. `nombre = str(meta.get("shortName") or meta.get("longName") or simbolo).strip()[:80]`;
   `tipo = str(meta.get("instrumentType") or "desconocido")`.
7. Puntos: `tiempos = resultado[0].get("timestamp") or []`;
   `cierres = (((resultado[0].get("indicators") or {}).get("quote") or [{}])[0].get("close")) or []`.
   Recorrer `zip(tiempos, cierres)`; saltar si el cierre es `None`, `bool`, no numérico o `<= 0`
   (**nunca** rellenar huecos); punto = `(datetime.fromtimestamp(t, UTC), Decimal(c) / divisor)`.
8. Devolver `Serie(simbolo, rango, divisa, tuple(puntos), Cotizacion(simbolo, nombre, precio, divisa, tipo, fecha, abierto))`.

## Clase `Yahoo`
```python
class Yahoo:
    def __init__(self, descargar: Callable[[str], bytes] = descargar_http,
                 reloj: Callable[[], datetime] = ahora_utc, intervalo_minimo: int = 60) -> None
```
Estado: `self._descargar = descargar`, `self._reloj = reloj`, `self._intervalo = intervalo_minimo`, `self._cache: dict[tuple[str,str], tuple[datetime, Serie | ErrorMercado]]`,
`self._candados: dict[tuple[str,str], threading.Lock]`, `self._candado = threading.Lock()`.

### `serie(simbolo, rango) -> Serie`
1. `s = normalizar_simbolo(simbolo)`; `rango not in RANGOS` →
   `ErrorValidacion("Rango no válido: use 1d, 5d, 1mo, 6mo, 1y o 5y")`.
2. `clave = (s, rango)`; obtener/crear su `Lock` bajo `self._candado`; entrar en ese `Lock`.
3. `ahora = reloj()`. Si hay caché y `(ahora - momento).total_seconds() < intervalo_minimo`:
   devolver la `Serie` o relanzar el `ErrorMercado` guardado (los errores también se cachean).
4. Si no: `try: contenido = descargar(construir_url(s, rango)); r = analizar(contenido, s, rango, ahora)`
   `except ErrorMercado as e: r = e`. Guardar `(ahora, r)`; devolver o lanzar.

### `cotizacion(simbolo) -> Cotizacion`
1. `s = normalizar_simbolo(simbolo)`; `ahora = reloj()`.
2. Entre las entradas de caché de `s` (cualquier rango) que sean `Serie` y tengan
   `(ahora - momento) < intervalo_minimo`, elegir la más reciente y devolver su `.cotizacion`.
3. Si no hay → `return self.serie(s, "1d").cotizacion`.

### `cambio_eurusd() -> Cotizacion`
`c = cotizacion(SIMBOLO_CAMBIO)`; si `c.divisa != "USD"` → `ErrorMercado("Tipo de cambio EUR/USD no válido")`.
Devuelve `c` (su `precio` = USD por 1 EUR; para pasar USD a EUR se **divide** por él).

## Datos de prueba (`test_mercado.py`)
```python
T0E = 1796742000   # T0
def respuesta(simbolo, precio, divisa="USD", tipo="EQUITY", hora=T0E - 120,
              inicio=T0E - 3600, fin=T0E + 3600, tiempos=(), cierres=()):
    return ('{"chart":{"result":[{"meta":{"currency":"%s","symbol":"%s","instrumentType":"%s",'
            '"regularMarketPrice":%s,"regularMarketTime":%d,"shortName":"Nombre %s",'
            '"currentTradingPeriod":{"regular":{"start":%d,"end":%d}}},'
            '"timestamp":[%s],"indicators":{"quote":[{"close":[%s]}]}}],"error":null}}'
            % (divisa, simbolo, tipo, precio, hora, simbolo, inicio, fin,
               ",".join(str(t) for t in tiempos), ",".join(cierres))).encode()
ERROR_404 = b'{"chart":{"result":null,"error":{"code":"Not Found","description":"No data found, symbol may be delisted"}}}'
```
Descargador falso: clase con `respuestas: dict[url, bytes | Exception]` y `llamadas: list[str]`;
si la respuesta es excepción, la lanza. Reloj: lista mutable `[T0]`.

## Criterios de aceptación
| # | Montaje | Esperado |
|---|---|---|
| Y1 | `respuesta("AAPL","242.84")`; `cotizacion("aapl")` | `precio == Decimal("242.84")` y `isinstance(precio, Decimal)`; divisa `USD`; tipo `EQUITY`; fecha `datetime(2026,12,8,14,58,tzinfo=UTC)`; `abierto` True; nombre `Nombre AAPL`; fuente `FUENTE_YAHOO`; URL llamada `…/chart/AAPL?range=1d&interval=5m` |
| Y2 | `respuesta("VOD.L","72.5","GBp",tiempos=(T0E-7200,T0E-3600,T0E),cierres=("72.0","null","73.0"))`; `serie("VOD.L","1d")` | cotización precio `Decimal("0.725")`, divisa `GBP`; puntos = 2: `(T0-2h, 0.72)` y `(T0, 0.73)` (el `null` se salta) |
| Y3 | `respuesta("^IBEX","11850.3","EUR","INDEX")` | URL `…/chart/%5EIBEX?range=1d&interval=5m`; tipo `INDEX` |
| Y4 | `respuesta("EURUSD=X","1.0843","USD","CURRENCY")`; `cambio_eurusd()` | URL `…/chart/EURUSD=X?range=1d&interval=5m`; precio `Decimal("1.0843")` |
| Y5 | `inicio=T0E+3600, fin=T0E+7200` | `abierto` False |
| Y6 | `ERROR_404` para ZZZZ | `ErrorMercado`: `Yahoo no tiene datos de ZZZZ: No data found, symbol may be delisted` |
| Y7 | `b"<html>"` | `Respuesta de Yahoo no válida para AAPL` |
| Y8 | precio `0` | `Respuesta de Yahoo sin precio para AAPL` |
| Y9 | `cotizacion("AAPL")` en T0 y T0+59 s | 1 llamada; en T0+60 s → 2 llamadas |
| Y10 | El falso lanza `ErrorMercado("No se pudo conectar con Yahoo Finance")`; 2 llamadas a `cotizacion` en T0 y T0+30 s | ambas lanzan ese mensaje; 1 sola llamada al descargador |
| Y11 | `serie("AAPL","1mo")` y luego `cotizacion("AAPL")` en T0+10 s | 1 llamada (URL `range=1mo&interval=1d`) |
| Y12 | `serie("AAPL","2y")` | `ErrorValidacion`: `Rango no válido: use 1d, 5d, 1mo, 6mo, 1y o 5y` |
| Y13 | `cotizacion("a b")` | `ErrorValidacion`: `Símbolo no válido: «A B»`; 0 llamadas |
| Y14 | `EURUSD=X` con divisa `EUR` | `cambio_eurusd()` → `Tipo de cambio EUR/USD no válido` |
| Y15 | `Yahoo()` sin argumentos | `_descargar is descargar_http` (comprobar el atributo; **no** llamar) |
