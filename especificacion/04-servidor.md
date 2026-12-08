# Paquete 4 — `servidor.py`, `test_servidor.py`, `README.md`

> Antes de fusionar, aplicar OC7 de [06](06-revision-interfaces-y-esquema.md).

Usa `comun`, `motor`, `mercado`. No modifica esos ficheros. Base: `http.server.BaseHTTPRequestHandler`
+ `ThreadingHTTPServer` (**no** `SimpleHTTPRequestHandler`: nada de listar carpetas ni servir ficheros arbitrarios).

## Constantes
```python
HOST = "127.0.0.1"; PUERTO = 8765; MAX_CUERPO = 10_000
CARPETA_WEB = Path(__file__).resolve().parent / "web"
ESTATICOS = {"/": ("index.html", "text/html; charset=utf-8"),
             "/index.html": ("index.html", "text/html; charset=utf-8"),
             "/app.js": ("app.js", "text/javascript; charset=utf-8"),
             "/style.css": ("style.css", "text/css; charset=utf-8")}
AVISO = "SIMULACIÓN: dinero ficticio, sin conexión con ningún bróker. No es una recomendación de inversión."
AVISO_COMPARATIVA = ("Patrimonio en EUR; ^IBEX en EUR, ^GSPC e ^IXIC en USD sin convertir. "
                     "Los índices son de precio (sin dividendos). Base 100 = primer día con foto del patrimonio.")
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; "
       "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
```

## Bloque `MERCADO` (JSON común para cualquier cotización)
`describir(cot: Cotizacion, ahora) -> dict`:
```json
{"precio":"4.50","divisa":"EUR","fecha":"2026-12-08T14:59:00Z","edad_minutos":1,
 "estado":"en_hora|retrasado|cerrado","fuente":"Yahoo Finance (API no documentada)"}
```
`edad_minutos = max(0, minutos_arriba(edad_segundos(cot, ahora)))`; `estado = estado_dato(cot, ahora)`.

## Clase `App`
```python
class App:
    def __init__(self, motor: Motor, mercado, reloj: Callable[[], datetime] = ahora_utc) -> None
```
- `_cot(simbolo) -> tuple[Cotizacion | None, str | None]`: `mercado.cotizacion`; captura
  `ErrorMercado`/`ErrorValidacion` → `(None, str(e))`.
- `_cambio() -> tuple[Cotizacion | None, str | None]`: igual con `mercado.cambio_eurusd()`.
- `valoracion() -> tuple[dict, dict[str, dict]]`: posiciones = `motor.valorar({})["posiciones"]`
  (solo para saber los símbolos). Para cada símbolo: `cot, err = _cot(s)`; si `cot` y divisa `EUR` →
  `(cot.precio, Decimal(1))`; si `USD` → pedir `_cambio()` (una sola vez por llamada) y
  `(cot.precio, cambio.precio)` o `None` si falta; otra divisa → `None`. Devuelve
  `(motor.valorar(precios), {s: {"mercado": describir(cot, self.reloj()) | None, "error": err | None}})`.
- `ciclo() -> None`:
  1. `motor.caducar_vencidas()`.
  2. Para cada `o` de `motor.ordenes_pendientes()` (id ascendente; las antiguas tienen prioridad):
     `cot,_ = _cot(o["simbolo"])`; `cambio = _cambio()[0] if o["divisa"]=="USD" else None`;
     `motor.evaluar_orden(o["id"], cot, cambio)`. Cualquier excepción por orden →
     `traceback.print_exc(file=sys.stderr)` y seguir con la siguiente.
  3. `v,_ = valoracion()`; `motor.guardar_foto(v)` (excepción → traza y seguir).
- `bucle(parar: threading.Event, intervalo: int = 60)`: `while True: try ciclo() except: traza;`
  `if parar.wait(intervalo): break`. (Primera vuelta inmediata.)
- `preparar_orden(datos: dict) -> tuple`: si `datos` no es dict → `ErrorValidacion("Se esperaba un objeto JSON")`.
  `s = Motor.normalizar_simbolo(datos.get("simbolo"))` (**antes** de pedir nada a la red);
  `cot = mercado.cotizacion(s)` (`ErrorMercado` → `ErrorMercado(f"No se puede crear la orden: {e}")`);
  si `cot.divisa == "USD"`: `cambio = mercado.cambio_eurusd()` (mismo envoltorio); si no `None`.
  Devuelve `(s, datos.get("lado"), datos.get("tipo"), datos.get("cantidad"), datos.get("limite"), cot, cambio)`.
- `vista_previa(datos) -> dict`: `motor.previsualizar(*preparar_orden(datos))`.
- `crear_orden(datos) -> dict`: `args = preparar_orden(datos)`; `oid = motor.crear_orden(*args)`;
  `motor.evaluar_orden(oid, args[5], args[6])`; devuelve `{"orden": motor.orden(oid)}`.
- `cancelar(oid: int) -> dict`: `{"orden": motor.cancelar_orden(oid)}`.
- `panel() -> dict`, `cotizacion(simbolo)`, `serie(simbolo, rango)`, `comparativa()`: ver JSON abajo.
  **Nunca** lanzan por fallo de mercado salvo `cotizacion`/`serie` (503).

## Rutas
| Método y ruta | Respuesta 2xx |
|---|---|
| `GET /`, `/index.html`, `/app.js`, `/style.css` | fichero de `CARPETA_WEB` (leído en cada petición) |
| `GET /api/panel` | `PANEL` |
| `GET /api/ordenes` | `{"ordenes": motor.ordenes()}` |
| `GET /api/movimientos` | `{"movimientos": motor.movimientos()}` |
| `GET /api/cotizacion?simbolo=X` | `FICHA` |
| `GET /api/serie?simbolo=X&rango=1mo` | `SERIE` |
| `GET /api/comparativa` | `COMPARATIVA` |
| `POST /api/ordenes/vista-previa` | 200 `motor.previsualizar(...)` |
| `POST /api/ordenes` | **201** `{"orden": {...}}` |
| `POST /api/ordenes/<id>/cancelar` (id `^[0-9]{1,9}$`, cuerpo `{}`) | 200 `{"orden": {...}}` |
Cualquier otra ruta → 404 `{"error":"Ruta no encontrada"}`. Query: `urllib.parse.parse_qs(query, max_num_fields=5)`,
primer valor; falta `simbolo` → 400 `{"error":"Falta el parámetro simbolo"}`; falta `rango` → usar `"1mo"`.

### `PANEL`
```json
{"aviso":"<AVISO>","generado":"2026-12-08T15:00:00Z",
 "cuenta":{"capital_inicial":"100000.00","efectivo":"99954.00","reservado":"0.00","disponible":"99954.00",
           "invertido":"45.00","patrimonio":"99999.00","realizado":"0.00","no_realizado":"-1.00","resultado":"-1.00"},
 "faltan":[],
 "posiciones":[{"simbolo":"SAN.MC","nombre":"Nombre SAN.MC","divisa":"EUR","cantidad":10,"reservadas":0,
   "coste_eur":"46.00","precio_medio_eur":"4.6000","realizado_eur":"0.00","precio":"4.50","cambio":"1",
   "valor_eur":"45.00","no_realizado_eur":"-1.00","mercado":{MERCADO},"error":null}],
 "indices":[{"simbolo":"^IBEX","nombre":"IBEX 35","mercado":{MERCADO}|null,"error":null|"texto"}, …3],
 "cambio":{"simbolo":"EURUSD=X","nombre":"EUR/USD","mercado":{MERCADO}|null,"error":null|"texto"}}
```
`cuenta` = claves escalares de `valoracion()[0]` (con `null` donde sean `None`); `posiciones` = las de la
valoración más `mercado`/`error` de su símbolo. Índices en el orden de `mercado.INDICES`.

### `FICHA`
`s = mercado.normalizar_simbolo(simbolo)`; `cot = mercado.cotizacion(s)`;
`motivo = Motor.motivo_no_operable(s, cot)` precedido de `Motor.normalizar_simbolo(s)` (si este lanza,
`motivo = str(error)`).
```json
{"simbolo":"AAPL","nombre":"Apple Inc.","tipo":"EQUITY","mercado":{MERCADO},"operable":true,"motivo_no_operable":null}
```

### `SERIE`
```json
{"simbolo":"AAPL","rango":"1mo","divisa":"USD","puntos":[["2026-12-01T14:30:00Z","238.10"],…],"mercado":{MERCADO}}
```

### `COMPARATIVA`
1. `fotos = motor.fotos_diarias()`. Vacío → `{"aviso":AVISO_COMPARATIVA,"base":null,"series":[],"mensaje":"Aún no hay fotos diarias del patrimonio."}`.
2. `base = fotos[0][0]`; `dias = (reloj().date() - date.fromisoformat(base)).days`;
   `rango = "1mo" si dias <= 25; "6mo" si <= 175; "1y" si <= 360; si no "5y"`.
3. `normalizar(puntos: list[(dia, Decimal)]) -> list[[dia, str]]`: quedarse con `dia >= base`; si
   vacío → `[]`; `b = primer valor`; cada punto → `[dia, format(centimos(v * 100 / b), "f")]`.
4. Serie del patrimonio: `{"simbolo":"PATRIMONIO","nombre":"Cartera simulada (EUR)","puntos":normalizar(fotos),"error":null}`.
5. Por cada índice de `INDICES`: `mercado.serie(simbolo, rango)`; puntos `(fecha.date().isoformat(), valor)`;
   si hay varios del mismo día, quedarse con el **último**; `normalizar`. `ErrorMercado`/`ErrorValidacion` →
   `{"simbolo":…,"nombre":…,"puntos":[],"error":str(e)}`.
6. Respuesta `{"aviso":AVISO_COMPARATIVA,"base":base,"series":[patrimonio, ibex, gspc, ixic],"mensaje":null}`.

## Manejador (`crear_manejador(app) -> type`, `crear_servidor(app, puerto=PUERTO) -> ThreadingHTTPServer`)
`crear_servidor` enlaza **solo** `(HOST, puerto)`, `daemon_threads = True`. `puerto=0` permitido (pruebas).
`puerto_real = self.server.server_address[1]`.

Cabeceras en **todas** las respuestas: `Content-Type`, `Content-Length`, `Cache-Control: no-store`,
`X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `Content-Security-Policy: CSP`.
JSON: `json.dumps(a_json(obj), ensure_ascii=False).encode("utf-8")`, `application/json; charset=utf-8`.
`log_message` → no escribe nada.

### Comprobaciones (en este orden; la primera que falla responde y corta)
GET y POST:
1. `Host` debe ser exactamente `f"127.0.0.1:{puerto_real}"` o `f"localhost:{puerto_real}"` → si no, 403 `Host no permitido`.
Solo POST:
2. `Origin` presente y distinto de `http://127.0.0.1:{p}` y `http://localhost:{p}` → 403 `Origen no permitido`.
3. `X-Paper-Trading != "1"` → 403 `Falta la cabecera X-Paper-Trading`.
4. `Content-Type` no empieza por `application/json` → 415 `El cuerpo debe ser JSON (Content-Type: application/json)`.
5. Sin `Content-Length` → 411 `Falta Content-Length`; no es entero `>= 0` → 400 `Content-Length no válido`;
   `> MAX_CUERPO` → 413 `Cuerpo demasiado grande (máximo 10000 bytes)` **sin leer** el cuerpo y con
   `self.close_connection = True`.
6. Leer exactamente `Content-Length` bytes; `json.loads(..., parse_float=Decimal)`; fallo → 400 `JSON no válido`.
(Mensajes en `{"error": "..."}`.)

### Errores al despachar
`ErrorValidacion` → 400; `ErrorMercado` → 503; cualquier otra excepción → traza a `stderr` y 500
`{"error":"Error interno"}`. El panel y la comparativa capturan internamente: siempre 200.

## `main()`
`argparse`: `--puerto` (int, 8765), `--datos` (por defecto `Path(os.environ.get("USERPROFILE", Path.home())) / "paper-trading-datos"`),
`--capital` ("100000.00"), `--comision-pct` ("0"), `--comision-min` ("1.00").
1. `dentro_del_repo(ruta)`: buscar hacia arriba desde `Path(__file__).resolve().parent` una carpeta con
   `.git`; si existe y `ruta.resolve()` es ella o está dentro → `True`. Si lo es → imprimir
   `La base de datos no puede estar dentro del repositorio` en `stderr` y `sys.exit(2)`.
2. Crear carpeta, `Motor(datos / "cuenta.sqlite3", ...)`, `Yahoo()`, `App`, servidor, hilo `daemon`
   con `app.bucle(parar)`.
3. `print(f"Paper trading (simulación) en http://127.0.0.1:{puerto}/  -  Ctrl+C para parar")`.
   **No** abrir navegador. `serve_forever()`; `KeyboardInterrupt` → `parar.set()`, `shutdown()`, `server_close()`.

## `README.md` (máx. 40 líneas)
Secciones: Qué es (simulación, dinero ficticio, sin bróker, sin recomendaciones) · Arrancar
(`python servidor.py`, abrir `http://127.0.0.1:8765/`, dónde queda la BD, opciones) · Pruebas
(`python -m unittest -v` desde la carpeta) · Qué no hace (dividendos, splits, festivos, GBP, ETF,
varios usuarios, cortos, fracciones) · Límites de la fuente (Yahoo no documentado, puede cambiar o
cortar, datos posiblemente retrasados, uso personal, sin horquilla ni deslizamiento).

## Criterios de aceptación (`test_servidor.py`)
Montaje: BD temporal; reloj `[T0]`; `ProveedorFalso` con `cotizaciones: dict[str, Cotizacion]`,
`series: dict[(s, rango), Serie | Exception]`, `llamadas: list[str]` (anota el símbolo de cada
llamada a `cotizacion`/`serie`/`cambio_eurusd`), `caido: bool` (si `True`, todo lanza
`ErrorMercado("No se pudo conectar con Yahoo Finance")`); símbolo ausente →
`ErrorMercado(f"Yahoo no tiene datos de {s}")`. `crear_servidor(app, 0)` en un hilo; peticiones con
`http.client.HTTPConnection("127.0.0.1", puerto)`. `POSTJ` = cabeceras `Content-Type: application/json`
y `X-Paper-Trading: 1`. Cotización SAN.MC 4.50 EUR abierta, fecha `T0-60s`; índices con precios cualesquiera.

| # | Petición | Esperado |
|---|---|---|
| S1 | `GET /` | 200, `text/html`, cabecera CSP igual a `CSP` |
| S2 | `GET /api/panel` con `Host: ejemplo.com` | 403 `{"error":"Host no permitido"}` |
| S3 | `POST /api/ordenes` sin `X-Paper-Trading` | 403 `Falta la cabecera X-Paper-Trading` |
| S4 | `POST` con `Origin: http://ejemplo.com` | 403 `Origen no permitido` |
| S5 | `POST` con `Content-Type: text/plain` | 415 |
| S6 | `putrequest` + `Content-Length: 20000` sin cuerpo | 413 `Cuerpo demasiado grande (máximo 10000 bytes)` |
| S7 | `POST` sin `Content-Length` ni cuerpo | 411 |
| S8 | cuerpo `{no json` | 400 `JSON no válido` |
| S9 | `GET /motor.py`, `GET /../motor.py`, `GET /web/` | 404 |
| S10 | `caido=True`; `GET /api/panel` | 200; `cuenta.patrimonio == "100000.00"`; los 3 índices con `mercado: null` y `error: "No se pudo conectar con Yahoo Finance"` |
| S11 | `POST /api/ordenes/vista-previa` `{"simbolo":"SAN.MC","lado":"compra","tipo":"mercado","cantidad":"10"}` | 200; `reserva_eur "48.25"`, `importe_estimado_eur "46.00"`, `ejecutable_ahora true`; `GET /api/ordenes` → lista vacía |
| S12 | `POST /api/ordenes` mismo cuerpo | 201; `orden.estado "ejecutada"`; panel: `efectivo "99954.00"`, `patrimonio "99999.00"`, `no_realizado "-1.00"` |
| S13 | Tras S12, `caido=True`; panel | 200; `patrimonio null`; `faltan ["SAN.MC"]`; posición con `mercado null` |
| S14 | `POST /api/ordenes` con `"simbolo":"^IBEX"` | 400 `Ticker no válido: «^IBEX»`; el proveedor no recibió ninguna llamada |
| S15 | `"cantidad": 1.5` (número JSON) | 400 `La cantidad debe ser un número entero de acciones entre 1 y 1000000` |
| S16 | SAN.MC sin cotización en el falso | 503 `No se puede crear la orden: Yahoo no tiene datos de SAN.MC` |
| S17 | Orden limitada `"limite":"4.40"` → `pendiente`; `POST /api/ordenes/1/cancelar` `{}` | 200 `estado "cancelada"`; repetir → 400 `La orden 1 no está pendiente (estado: cancelada)` |
| S18 | SAN.MC cerrada → orden `pendiente`; cambiar a abierta y fecha `T0-60s`; `app.ciclo()` | orden `ejecutada`; `motor.fotos_diarias()` tiene 1 fila |
| S19 | Comparativa: `guardar_foto` con reloj 2026-12-01/02/03 a las 20:00Z y patrimonios 100000.00/101000.00/99000.00; reloj final 2026-12-03T20:00Z; series `("^IBEX","1mo")` cierres 10000/10100/9950 los días 1/2/3 a las 08:00Z; `("^GSPC","1mo")` 6000/6060 los días 2/3; `^IXIC` lanza `ErrorMercado("x")` | `base "2026-12-01"`; PATRIMONIO `[["2026-12-01","100.00"],["2026-12-02","101.00"],["2026-12-03","99.00"]]`; ^IBEX `["100.00","101.00","99.50"]`; ^GSPC `[["2026-12-02","100.00"],["2026-12-03","101.00"]]`; ^IXIC `puntos []`, `error "x"` |
| S20 | `GET /api/cotizacion?simbolo=^IBEX` (cot tipo INDEX) | 200; `operable false`; `motivo_no_operable "Ticker no válido: «^IBEX»"` |
| S21 | `dentro_del_repo(Path(servidor.__file__).parent / "x")` / `dentro_del_repo(Path(tempdir))` | `True` / `False` |
