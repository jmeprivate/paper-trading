# Paquete 2 — `motor.py` (contabilidad y órdenes)

> Antes de fusionar, aplicar OC2–OC8 de [06](06-revision-interfaces-y-esquema.md) (el esquema SQL de abajo queda sustituido por el de 06).

Ficheros: `motor.py`, `test_motor.py`. Solo importa de `comun.py` y de la biblioteca estándar.
Sin red. Sin hilos propios (pero debe ser seguro llamarlo desde varios hilos).

## Constantes
```python
TICKER_OPERABLE = re.compile(r"^[A-Z0-9][A-Z0-9.\-]{0,14}$")   # sin ^ ni =  -> índices/divisas fuera
DIVISAS_OPERABLES = ("EUR", "USD")
MAX_CANTIDAD = 1_000_000
RE_CANTIDAD = re.compile(r"^[0-9]{1,7}$")
RE_LIMITE = re.compile(r"^[0-9]{1,7}(\.[0-9]{1,4})?$")
MINUTOS_ENTRE_FOTOS = 15
AVISO_PRECIO = "Se usa el último precio publicado; no hay horquilla compra/venta ni deslizamiento simulado."
AVISO_CAMBIO = "Importe convertido de USD a EUR con el cambio EUR/USD {cambio}; al ejecutar se usará el cambio de ese momento."
AVISO_MARGEN = "Se reserva un {pct} % extra por si el precio o el cambio suben antes de ejecutarse."
MOTIVO_EJECUTADA = "Ejecutada al último precio disponible (sin horquilla compra/venta)"
```

## Esquema SQL (se ejecuta con `executescript` en `__init__`, todo `IF NOT EXISTS`)
```sql
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS ordenes(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  simbolo TEXT NOT NULL, nombre TEXT NOT NULL,
  lado TEXT NOT NULL CHECK(lado IN ('compra','venta')),
  tipo TEXT NOT NULL CHECK(tipo IN ('mercado','limitada')),
  cantidad TEXT NOT NULL, limite TEXT, divisa TEXT NOT NULL,
  precio_ref TEXT NOT NULL, cambio_ref TEXT NOT NULL, reserva_eur TEXT NOT NULL,
  estado TEXT NOT NULL CHECK(estado IN ('pendiente','ejecutada','cancelada','rechazada','caducada')),
  motivo TEXT NOT NULL, creada TEXT NOT NULL, actualizada TEXT NOT NULL, caduca TEXT NOT NULL,
  CHECK((tipo='limitada') = (limite IS NOT NULL)));
CREATE TABLE IF NOT EXISTS movimientos(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  fecha TEXT NOT NULL,
  tipo TEXT NOT NULL CHECK(tipo IN ('deposito','compra','venta')),
  orden_id INTEGER UNIQUE REFERENCES ordenes(id),
  simbolo TEXT, nombre TEXT, cantidad TEXT NOT NULL DEFAULT '0',
  precio TEXT, divisa TEXT, cambio TEXT,
  bruto_eur TEXT NOT NULL, comision_eur TEXT NOT NULL, importe_eur TEXT NOT NULL,
  fecha_cotizacion TEXT, fecha_cambio TEXT, fuente TEXT,
  CHECK((tipo='deposito') = (orden_id IS NULL)));
CREATE UNIQUE INDEX IF NOT EXISTS un_solo_deposito ON movimientos(tipo) WHERE tipo='deposito';
CREATE TABLE IF NOT EXISTS fotos_intradia(id INTEGER PRIMARY KEY AUTOINCREMENT, fecha TEXT NOT NULL,
  patrimonio TEXT NOT NULL, efectivo TEXT NOT NULL, invertido TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS fotos_diarias(dia TEXT PRIMARY KEY, fecha TEXT NOT NULL,
  patrimonio TEXT NOT NULL, efectivo TEXT NOT NULL, invertido TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS mov_sin_update BEFORE UPDATE ON movimientos
  BEGIN SELECT RAISE(ABORT,'El libro de movimientos es inmutable'); END;
CREATE TRIGGER IF NOT EXISTS mov_sin_delete BEFORE DELETE ON movimientos
  BEGIN SELECT RAISE(ABORT,'El libro de movimientos es inmutable'); END;
CREATE TRIGGER IF NOT EXISTS mov_solo_orden_pendiente BEFORE INSERT ON movimientos
  WHEN NEW.orden_id IS NOT NULL AND (SELECT estado FROM ordenes WHERE id=NEW.orden_id) IS NOT 'pendiente'
  BEGIN SELECT RAISE(ABORT,'La orden no está pendiente'); END;
CREATE TRIGGER IF NOT EXISTS ord_sin_delete BEFORE DELETE ON ordenes
  BEGIN SELECT RAISE(ABORT,'Las órdenes no se borran'); END;
CREATE TRIGGER IF NOT EXISTS ord_estado_final BEFORE UPDATE ON ordenes WHEN OLD.estado <> 'pendiente'
  BEGIN SELECT RAISE(ABORT,'La orden ya está en un estado final'); END;
CREATE TRIGGER IF NOT EXISTS ord_campos_fijos BEFORE UPDATE ON ordenes
  WHEN NEW.simbolo IS NOT OLD.simbolo OR NEW.lado IS NOT OLD.lado OR NEW.tipo IS NOT OLD.tipo
    OR NEW.cantidad IS NOT OLD.cantidad OR NEW.limite IS NOT OLD.limite OR NEW.divisa IS NOT OLD.divisa
    OR NEW.reserva_eur IS NOT OLD.reserva_eur OR NEW.creada IS NOT OLD.creada OR NEW.caduca IS NOT OLD.caduca
  BEGIN SELECT RAISE(ABORT,'Los datos de la orden no se modifican'); END;
```
Formato de texto guardado: importes EUR `format(centimos(x), "f")` ("46.00"); precios y cambios
`format(x, "f")` tal como llegan; cambio de EUR = `"1"`; cantidades `str(int)`; fechas `iso()`.

## Conexiones y transacciones
- `_conectar()`: `sqlite3.connect(ruta, timeout=30, isolation_level=None)`, `row_factory=sqlite3.Row`,
  `PRAGMA foreign_keys=ON`, `PRAGMA busy_timeout=30000`.
- `_transaccion()` (`contextlib.contextmanager`): conecta, `BEGIN IMMEDIATE`, `yield con`, `COMMIT`;
  ante cualquier excepción `ROLLBACK` y relanzar; `finally: con.close()`.
- `_lectura()`: igual con `BEGIN` (diferido) y `COMMIT` al final (instantánea coherente).
- **Toda** operación que lee saldo y luego escribe lo hace dentro de una sola `_transaccion()`.

## Clase `Motor`
```python
class Motor:
    def __init__(self, ruta_bd, *, capital_inicial: str = "100000.00", comision_pct: str = "0",
                 comision_min: str = "1.00", margen_reserva: str = "0.05", caducidad_dias: int = 30,
                 reloj: Callable[[], datetime] = ahora_utc) -> None
```
`__init__`: guarda parámetros como `Decimal` (`a_decimal`), crea esquema; en una `_transaccion()`,
si no existe movimiento `deposito`, inserta: `fecha=iso(reloj())`, `tipo='deposito'`,
`bruto_eur=importe_eur=format(centimos(capital),"f")`, `comision_eur='0.00'`. Si ya existe, el
capital del parámetro se ignora (manda la BD). `comision_pct` es fracción: `"0.002"` = 0,2 %.

### Utilidades
- `comision(bruto_eur) -> Decimal`: `max(comision_min, centimos(bruto_eur * comision_pct))`.
- `normalizar_simbolo(simbolo) -> str` (staticmethod): si no es `str` →
  `ErrorValidacion("Ticker no válido")`; `s = simbolo.strip().upper()`; si no casa
  `TICKER_OPERABLE` → `ErrorValidacion(f"Ticker no válido: «{s}»")`.
- `motivo_no_operable(simbolo: str, cot: Cotizacion) -> str | None` (staticmethod): en este orden
  1. `cot.tipo != "EQUITY"` → `f"{simbolo} no es una acción ({cot.tipo}); solo se pueden comprar o vender acciones"`
  2. `cot.divisa not in DIVISAS_OPERABLES` → `f"Divisa no admitida: {cot.divisa}. En esta versión solo se opera en EUR y USD"`
  3. `None`.

### `_validar(simbolo, lado, tipo, cantidad, limite, cot, cambio) -> dict` (sin BD)
Orden exacto; el primer fallo lanza:
1. `s = normalizar_simbolo(simbolo)`.
2. `lado not in ("compra","venta")` → `ErrorValidacion("Lado no válido: use «compra» o «venta»")`.
3. `tipo not in ("mercado","limitada")` → `ErrorValidacion("Tipo no válido: use «mercado» o «limitada»")`.
4. Cantidad: válida solo si es `int` (no `bool`) o `str` que casa `RE_CANTIDAD`; `q = int(...)`;
   `1 <= q <= MAX_CANTIDAD`. Si no → `ErrorValidacion("La cantidad debe ser un número entero de acciones entre 1 y 1000000")`.
5. Límite: si `tipo == "mercado"` y `limite is not None` → `ErrorValidacion("Una orden de mercado no lleva precio límite")`.
   Si `tipo == "limitada"`: válido solo si `str` que casa `RE_LIMITE` y `Decimal(limite) > 0`; si no →
   `ErrorValidacion("El precio límite debe ser un número positivo con hasta 4 decimales (ejemplo: 4.25)")`.
6. `cot is None` → `ErrorMercado(f"No hay cotización de {s}")`.
7. `motivo_no_operable(s, cot)` no es `None` → `ErrorValidacion(motivo)`.
8. Si `cot.divisa == "USD"`: `cambio is None` → `ErrorMercado("No hay tipo de cambio EUR/USD")`;
   `cambio_ref = cambio.precio`, `fecha_cambio = cambio.fecha`. Si `"EUR"`: `cambio_ref = Decimal(1)`, `fecha_cambio = None`.
9. Cálculos (q entero, todo `Decimal`):
   - `bruto_actual = centimos(q * cot.precio / cambio_ref)`; `com_actual = comision(bruto_actual)`.
   - Compra: `importe_estimado = bruto_actual + com_actual`;
     `factor = 1 si (tipo=="limitada" y divisa=="EUR") si no 1 + margen_reserva`;
     `precio_base = limite si limitada si no cot.precio`;
     `bruto_res = centimos(q * precio_base * factor / cambio_ref)`; `reserva = bruto_res + comision(bruto_res)`.
   - Venta: `importe_estimado = bruto_actual - com_actual`; `reserva = Decimal("0.00")`; `factor = 1`.
10. Devuelve dict: `simbolo, nombre=cot.nombre[:80], lado, tipo, cantidad=q, limite (Decimal|None),
    divisa, precio_ref=cot.precio, cambio_ref, bruto_actual, com_actual, importe_estimado, reserva, factor`.

### `_motivo_espera(o, cot, cambio, ahora) -> str | None`
`o` tiene `lado, tipo, limite (Decimal|None), divisa`. Primer motivo que aplique:
1. `cot is None` → `"Esperando: cotización no disponible"`
2. `not cot.abierto` → `"Esperando: mercado cerrado"`
3. `e = edad_segundos(cot, ahora)`: `e < -60` → `"Esperando: la hora de la cotización es posterior a la actual"`;
   `e > 1200` → `f"Esperando: la última cotización tiene {minutos_arriba(e)} minutos (máximo 20)"`
4. Si `o.divisa == "USD"`: `cambio is None` → `"Esperando: tipo de cambio EUR/USD no disponible"`;
   `ec = edad_segundos(cambio, ahora)`: `ec < -60` → `"Esperando: la hora del tipo de cambio es posterior a la actual"`;
   `ec > 1200` → `f"Esperando: el tipo de cambio tiene {minutos_arriba(ec)} minutos (máximo 20)"`.
   (Para el cambio **no** se exige `abierto`.)
5. Limitada: compra y `cot.precio > limite` →
   `f"Esperando: precio {texto_numero(cot.precio)} {d} por encima del límite {texto_numero(limite)} {d}"`;
   venta y `cot.precio < limite` → igual con `por debajo del límite`. (`d` = divisa; comparación siempre
   en la divisa de cotización, nunca en EUR.)
6. `None`.

### Lecturas de saldo (dentro de la conexión que se les pase)
Todas las sumas de importes empiezan en `Decimal("0.00")` (así, sin datos, el JSON da `"0.00"` y no `"0"`).
- `_efectivo(con)`: suma `Decimal(importe_eur)` de todos los movimientos.
- `_reservado(con, excluir_id=None)`: suma `reserva_eur` de órdenes `pendiente` y `lado='compra'`, salvo `excluir_id`.
- `_acciones_reservadas(con) -> dict[str,int]`: suma `cantidad` de pendientes `venta` por símbolo.
- `_cartera(con) -> (posiciones: dict, realizado_total: Decimal)`: recorrer movimientos `ORDER BY id`
  (ignorar `deposito`). Por símbolo `{cantidad:int, coste:Decimal, realizado:Decimal, divisa, nombre}`:
  - compra: `cantidad += q`; `coste += bruto + comision`; `divisa`, `nombre` = los del movimiento.
  - venta: `coste_vendido = centimos(coste * q / cantidad)`; `r = (bruto - comision) - coste_vendido`;
    `realizado += r`; `realizado_total += r`; `coste -= coste_vendido`; `cantidad -= q`.
Métodos públicos sin `_` (`efectivo()`, `reservado()`, `acciones_reservadas()`, `capital_inicial()`)
abren `_lectura()` y llaman a estos.

### `previsualizar(simbolo, lado, tipo, cantidad, limite, cot, cambio) -> dict` (no escribe)
`b = _validar(...)`; en `_lectura()`: `disponible = efectivo - reservado`; si venta,
`acciones_libres = posicion - reservadas` (0 si no hay posición). Aplica las mismas comprobaciones de
saldo que `crear_orden` (mismos mensajes). Devuelve:
```json
{"simbolo":"SAN.MC","nombre":"...","lado":"compra","tipo":"mercado","cantidad":10,"limite":null,
 "precio_ref":"4.50","divisa":"EUR","cambio_ref":"1","bruto_actual_eur":"45.00","comision_eur":"1.00",
 "importe_estimado_eur":"46.00","reserva_eur":"48.25","disponible_antes_eur":"100000.00",
 "disponible_despues_eur":"99951.75","acciones_libres":null,"ejecutable_ahora":true,"motivo_espera":null,
 "avisos":["<AVISO_PRECIO>","<AVISO_MARGEN con pct=5>"]}
```
(valores como `Decimal`/`int`/`None` en Python; el servidor aplica `a_json`.) `disponible_despues_eur
= disponible_antes - reserva`. `acciones_libres` solo en venta (en compra `None`). `motivo_espera =
_motivo_espera(b, cot, cambio, reloj())`; `ejecutable_ahora = motivo_espera is None`.
`avisos`: siempre `AVISO_PRECIO`; si USD, `AVISO_CAMBIO.format(cambio=texto_numero(cambio_ref, 4))`;
si compra y `factor != 1`, `AVISO_MARGEN.format(pct=texto_numero((margen*100).normalize(), 0))` → `"5"`.

### `crear_orden(simbolo, lado, tipo, cantidad, limite, cot, cambio) -> int`
1. `b = _validar(...)` (fuera de la transacción).
2. `_transaccion()`:
   - Venta: `libres = posicion - reservadas`; si `q > libres` →
     `ErrorValidacion(f"No tienes suficientes acciones de {s}: disponibles {libres}, pedidas {q}")`.
   - Compra: `libre = efectivo - reservado`; si `reserva > libre` →
     `ErrorValidacion(f"Efectivo insuficiente: hace falta reservar {texto_eur(reserva)} y hay {texto_eur(libre)} libres")`.
   - `INSERT` en `ordenes` con `estado='pendiente'`, `motivo='Pendiente de evaluar'`,
     `creada=actualizada=iso(ahora)`, `caduca=iso(ahora + timedelta(days=caducidad_dias))`.
3. Devuelve el `id`. **No** evalúa (lo hace quien llama).

### `evaluar_orden(orden_id, cot, cambio) -> str` (devuelve el estado final de la orden)
Todo en una `_transaccion()`; `ahora = reloj()`:
1. Leer la orden; no existe → `ErrorValidacion(f"La orden {orden_id} no existe")`.
   `estado != 'pendiente'` → devolver `estado` sin escribir nada.
2. `cot is not None and cot.simbolo != orden.simbolo` → `ValueError("La cotización no corresponde a la orden")`.
3. `ahora >= desde_iso(caduca)` → `_cerrar(con, id, 'caducada', f"Caducada: pasaron {caducidad_dias} días sin ejecutarse")`; devolver `'caducada'`.
4. `cot is not None and cot.divisa != orden.divisa` →
   `_cerrar(..., 'rechazada', f"Rechazada: la divisa de {s} cambió de {orden.divisa} a {cot.divisa}")`.
5. `m = _motivo_espera(o, cot, cambio, ahora)` con `o` = la fila de la orden y su `limite` pasado a
   `Decimal` (o `None`); si `m`: si `m != orden.motivo`, `UPDATE ordenes SET motivo=?, actualizada=?`; devolver `'pendiente'`.
6. Ejecución: `precio = cot.precio`; `cambio_x = cambio.precio si USD si no Decimal(1)`;
   `bruto = centimos(q * precio / cambio_x)`; `com = comision(bruto)`;
   `delta = -(bruto + com)` si compra, `bruto - com` si venta.
   `efectivo = _efectivo(con)`; `otras = _reservado(con, excluir_id=orden_id)`.
   - Venta y `posicion < q` → `_cerrar(..., 'rechazada', "Rechazada: no hay acciones suficientes")`.
   - `efectivo + delta < otras`:
     compra → `_cerrar(..., 'rechazada', f"Rechazada: el coste ({texto_eur(bruto+com)}) supera el efectivo libre ({texto_eur(efectivo-otras)})")`;
     venta → `_cerrar(..., 'rechazada', "Rechazada: la comisión dejaría el efectivo libre en negativo")`.
   - Si no: `INSERT INTO movimientos` (`fecha=iso(ahora)`, `tipo=lado`, `orden_id`, `simbolo`,
     `nombre`, `cantidad`, `precio=format(precio,"f")`, `divisa`, `cambio=format(cambio_x,"f")`,
     `bruto_eur`, `comision_eur`, `importe_eur=delta`, `fecha_cotizacion=iso(cot.fecha)`,
     `fecha_cambio=iso(cambio.fecha)` o `NULL`, `fuente=cot.fuente`) y luego
     `_cerrar(..., 'ejecutada', MOTIVO_EJECUTADA)`. Devolver `'ejecutada'`.
`_cerrar(con, id, estado, motivo)`: `UPDATE ordenes SET estado=?, motivo=?, actualizada=? WHERE id=? AND estado='pendiente'`;
si `rowcount != 1` → `RuntimeError("Transición de estado imposible")`.

### Otras operaciones
- `cancelar_orden(orden_id) -> dict`: en `_transaccion()`; no existe →
  `ErrorValidacion(f"La orden {orden_id} no existe")`; no pendiente →
  `ErrorValidacion(f"La orden {orden_id} no está pendiente (estado: {estado})")`; si no,
  `_cerrar(..., 'cancelada', "Cancelada por el usuario")`. Devuelve `orden(orden_id)`.
- `caducar_vencidas() -> int`: `UPDATE ordenes SET estado='caducada', motivo=?, actualizada=? WHERE estado='pendiente' AND caduca <= ?`
  con `iso(reloj())`; devuelve `rowcount`.
- `orden(id) -> dict`, `ordenes(limite=200) -> list[dict]` (`ORDER BY id DESC`),
  `ordenes_pendientes() -> list[dict]` (`ORDER BY id ASC`), `movimientos(limite=500)` (`ORDER BY id DESC`):
  filas como dict con los textos tal cual, salvo `id`, `orden_id` → `int` y `cantidad` → `int`.

### `valorar(precios: dict[str, tuple[Decimal, Decimal] | None]) -> dict`
`precios[simbolo] = (precio_en_divisa, cambio)`; falta o `None` = sin precio. Una `_lectura()`:
```python
{"capital_inicial", "efectivo", "reservado", "disponible": efectivo - reservado,
 "invertido": suma valor_eur | None si falta alguno, "patrimonio": efectivo + invertido | None,
 "realizado": realizado_total, "no_realizado": invertido - suma coste | None,
 "resultado": patrimonio - capital_inicial | None, "faltan": [simbolos sin precio, orden alfabético],
 "posiciones": [ {"simbolo","nombre","divisa","cantidad":int,"reservadas":int,"coste_eur",
   "precio_medio_eur": (coste/cantidad).quantize(Decimal("0.0001"), ROUND_HALF_UP),
   "realizado_eur","precio"|None,"cambio"|None,"valor_eur": centimos(cantidad*precio/cambio)|None,
   "no_realizado_eur": valor_eur - coste|None} ]}   # solo cantidad > 0, orden alfabético
```

### Fotos
- `guardar_foto(v: dict) -> bool`: usa `v["patrimonio"]`, `v["efectivo"]`, `v["invertido"]`. Si
  `patrimonio is None` → `False`. En `_transaccion()`, `ahora = reloj()`: si no hay intradía o la última
  tiene `fecha <= iso(ahora - 15 min)` → `INSERT` intradía. Siempre
  `INSERT INTO fotos_diarias ... ON CONFLICT(dia) DO UPDATE SET fecha=excluded.fecha, patrimonio=..., efectivo=..., invertido=...`
  con `dia = ahora.date().isoformat()` (UTC). Devuelve `True`.
- `fotos_diarias() -> list[tuple[str, Decimal]]`: `(dia, patrimonio)` `ORDER BY dia`.

## Criterios de aceptación (`test_motor.py`)
Montaje común: BD en directorio temporal; `reloj` = lista mutable `[T0]` con `lambda: r[0]`;
`Motor(ruta, reloj=...)` con valores por defecto (100.000,00; comisión 0 % y mínimo 1,00; margen 0,05).
Ayuda: `cot(s, precio, divisa="EUR", seg=60, abierto=True, tipo="EQUITY")` = `Cotizacion(s, "Nombre "+s,
Decimal(precio), divisa, tipo, T0 - timedelta(seconds=seg), abierto)`; `fx(precio, seg=60)` = `cot("EURUSD=X", precio, "USD", seg, True, "CURRENCY")`.
"Comprar" = `crear_orden` + `evaluar_orden` con la misma cotización.

| # | Acción | Resultado esperado |
|---|---|---|
| M1 | Comprar mercado SAN.MC 10 a 4.50 | `previsualizar` antes: reserva `48.25`, importe `46.00`, disponible_después `99951.75`. Tras ejecutar: estado `ejecutada`; movimiento bruto `45.00`, comisión `1.00`, importe `-46.00`; efectivo `99954.00`; posición 10, coste `46.00`, precio medio `4.6000`; reservado `0.00` |
| M2 | Tras M1, vender mercado 4 a 5.00 | efectivo `99973.00`; realizado `0.60`; posición 6, coste `27.60`. `valorar({"SAN.MC": (D("5.00"), D(1))})`: invertido `30.00`, no_realizado `2.40`, patrimonio `100003.00`, resultado `3.00` |
| M3 | Comprar mercado SAN.MC 30000 a 4.50 | `ErrorValidacion` `Efectivo insuficiente: hace falta reservar 141.751,00 EUR y hay 100.000,00 EUR libres`; 0 órdenes |
| M4 | Con 10 en cartera: vender 11 | `No tienes suficientes acciones de SAN.MC: disponibles 10, pedidas 11`. Con una venta pendiente de 6 (mercado cerrado), vender 5 → `disponibles 4, pedidas 5` |
| M5 | Comprar 10 a 4.50 y 10 a 5.10 | coste `98.00`, cantidad 20, precio medio `4.9000`, efectivo `99902.00` |
| M6 | Tras M5, vender 5 a 6.00 | realizado `4.50`; cantidad 15; coste `73.50`; efectivo `99931.00` |
| M7 | Motor `comision_pct="0.002"`: comprar 100 a 4.50 y 1000 a 4.50 | comisiones `1.00` y `9.00`; reserva de la 2.ª `4734.45`; efectivo `95040.00` |
| M8 | Motor `comision_pct="0.0025"`: comprar 1 a 1002.00 | comisión `2.51` (redondeo HALF_UP) |
| M9 | Comprar AAPL 3 a 200.00 USD, `fx("1.25")` | reserva `505.00`; bruto `480.00`; importe `-481.00`; efectivo `99519.00`; movimiento precio `200.00`, divisa `USD`, cambio `1.25` |
| M10 | Comprar AAPL 7 a 123.45 USD, `fx("1.0843")` | bruto `796.97`, importe `-797.97` |
| M11 | `cot("VOD.L","0.725","GBP")` | `Divisa no admitida: GBP. En esta versión solo se opera en EUR y USD` |
| M12 | `crear_orden("^IBEX", ...)` | `Ticker no válido: «^IBEX»`. Con `cot("SPX","5000",tipo="INDEX")` → `SPX no es una acción (INDEX); solo se pueden comprar o vender acciones` |
| M13 | Compra limitada SAN.MC 10, límite `"4.60"`, precio 4.50 | reserva `47.00`; ejecuta a 4.50 (no al límite): importe `-46.00` |
| M14 | Compra limitada límite `"4.40"`, precio 4.50 | `pendiente`, motivo `Esperando: precio 4,50 EUR por encima del límite 4,40 EUR`; reservado `45.00`; disponible `99955.00` |
| M15 | Con 10: venta limitada 10 límite `"5.00"`, precio 4.90 | motivo `Esperando: precio 4,90 EUR por debajo del límite 5,00 EUR`; acciones reservadas `{"SAN.MC": 10}` |
| M16 | Compra limitada AAPL 2 límite `"190.00"`, `fx("1.25")`; evaluar con precio 189.00 y `fx("1.20")` | reserva `320.20`; ejecuta: bruto `315.00`, importe `-316.00` |
| M17 | Cancelar la orden de M14 | estado `cancelada`, motivo `Cancelada por el usuario`, reservado `0.00`. Cancelar otra vez → `La orden 1 no está pendiente (estado: cancelada)`. Cancelar 99 → `La orden 99 no existe` |
| M18 | `evaluar_orden` dos veces sobre M1 | 2.ª llamada devuelve `ejecutada`; 1 solo movimiento `compra`. `INSERT` manual de otro movimiento con el mismo `orden_id` → `sqlite3.DatabaseError` |
| M19 | Concurrencia: capital `"1000.00"`, cot cerrada; 8 hilos con `threading.Barrier(8)` crean compra mercado 150 a 4.50 | exactamente 1 éxito; 7 `Efectivo insuficiente: hace falta reservar 709,75 EUR y hay 290,25 EUR libres`; reservado `709.75` |
| M20 | Concurrencia: una orden mercado pendiente; 8 hilos llaman `evaluar_orden` con cot abierta | todos devuelven `ejecutada`; 1 solo movimiento `compra` |
| M21 | Mercado cerrado (`abierto=False`) | `pendiente`, `Esperando: mercado cerrado`, 0 movimientos |
| M22 | Cotización con `seg=1260` | `Esperando: la última cotización tiene 21 minutos (máximo 20)`; con `seg=1200` → ejecuta; con `seg=-120` → `Esperando: la hora de la cotización es posterior a la actual` |
| M23 | AAPL con `fx("1.25", seg=1500)` | `Esperando: el tipo de cambio tiene 25 minutos (máximo 20)` |
| M24 | Capital `"1000.00"`. A: compra limitada 100 límite `"4.00"` (cerrado) → reserva `401.00`. B: compra mercado 120 ref 4.50 → reserva `568.00`. Evaluar B abierta a 5.00 | B `rechazada`: `Rechazada: el coste (601,00 EUR) supera el efectivo libre (599,00 EUR)`; efectivo `1000.00`; reservado `401.00` |
| M25 | Igual que M24 pero B a 4.90 | B `ejecutada` (coste 589,00 > su reserva 568,00 pero cabe); efectivo `411.00`; reservado `401.00` |
| M26 | Orden pendiente creada en T0; reloj `T0+30d-1s` → `caducar_vencidas()` | devuelve 0. Con `T0+30d` → 1; estado `caducada`, motivo `Caducada: pasaron 30 días sin ejecutarse`, reservado `0.00` |
| M27 | Conciliación tras M5+M6+M9, `valorar` con SAN.MC 5.50 y AAPL (210.00, 1.25) | efectivo `99450.00`; invertido `586.50` (82.50 + 504.00); patrimonio `100036.50`; realizado `4.50`; no_realizado `32.00`; además `patrimonio == capital + realizado + no_realizado`; `efectivo == suma de importe_eur`; un segundo `Motor` sobre la misma BD da la misma `valorar` |
| M28 | `UPDATE movimientos ...`, `DELETE FROM movimientos`, `DELETE FROM ordenes`, `UPDATE ordenes SET estado='pendiente'` sobre una ejecutada | todos `sqlite3.DatabaseError` |
| M29 | Validaciones: cantidad `"0"`, `"1.5"`, `1.5`; límite `"abc"`, `"4.12345"`; lado `"buy"`; mercado con límite | mensajes literales de `_validar` (cantidad con float: el mismo `ErrorValidacion` de cantidad) |
| M30 | `valorar({})` con posición SAN.MC | invertido, patrimonio, no_realizado, resultado `None`; `faltan == ["SAN.MC"]` |
| M31 | Fotos: `guardar_foto` en T0, T0+5min, T0+15min, T0+1d con patrimonios 100000.00/100010.00/100020.00/100030.00 | intradía: 3 filas; diarias: `[("2026-12-08", D("100020.00")), ("2026-12-09", D("100030.00"))]`; con patrimonio `None` → `False` |
