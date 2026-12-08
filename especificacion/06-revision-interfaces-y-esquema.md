# 06 — Revisión de interfaces y esquema (2026-12-08)

Revisado contra la especificación 01–05 (las copias implementadas de 1 y 3 no están en esta carpeta).
El esquema propuesto aquí se probó en SQLite real (triggers, índice, `user_version`, copia, huellas).
Las órdenes de cambio (OC) se aplican **después** de terminar cada paquete y **antes de fusionar**;
no interrumpen el trabajo en curso.

## Lo que está bien (sin cambios)
- Dinero `Decimal` como texto en BD y JSON; cantidades `int`; fechas ISO `Z` comparables como texto.
- Fronteras: motor sin red, mercado sin BD, `Cotizacion` inmutable como único objeto de intercambio.
- Saldo leído y escrito en la misma `BEGIN IMMEDIATE`; reserva fija por orden; prioridad por id.
- Libro sin UPDATE/DELETE, estados finales protegidos y `UNIQUE(orden_id)` contra ejecución doble.
- Copiar en el libro nombre, divisa, precio y cambio es correcto: son hechos históricos, no datos que se normalicen.
- Contrato web↔servidor: importes como texto, errores `{"error"}` con 400/503, panel que no se cae.
- Crecimiento de las fotos: intradía ≈ 96/día ≈ 35.000 filas y 3–4 MB/año; diarias ≈ 365/año. No hace falta tocar nada.

## Hallazgos
| # | Área | Hallazgo | Coste ahora | Coste si se deja | Cuándo |
|---|---|---|---|---|---|
| H1 | mercado | Yahoo manda precios con ruido de float (`238.10000610351562`): se graba así en el libro inmutable, se ve feo y una venta limitada a 4.50 no salta con `4.499999809…` | Bajo (paquete 3, ~15 líneas) | Medio: precios sucios en el libro para siempre | **OC1** |
| H2 | esquema | Sin versión de esquema (`CREATE IF NOT EXISTS` no evoluciona) ni copia antes de migrar; abriría sin quejarse la BD del prototipo anterior | Bajo | Alto: BD reales sin versión, habría que adivinar su estado | **OC2** |
| H3 | esquema | `CHECK(tipo IN ('deposito','compra','venta'))` y `CHECK((tipo='deposito') = (orden_id IS NULL))` impiden dividendos, splits y movimientos importados (entregas 2 y 3). En SQLite un CHECK solo se cambia **reconstruyendo la tabla** | Bajo | Alto: reconstruir el libro inmutable con datos reales | **OC3** |
| H4 | esquema | Sin `cuenta_id`: varias cuentas (entrega 3) exigiría reconstruir `movimientos`, la PK de `fotos_diarias` y el índice del depósito | Bajo (solo DDL con `DEFAULT 1`; las consultas no cambian aún) | Alto | **OC4** |
| H5 | libro | Los triggers impiden modificar por SQL, pero no detectan cambios hechos quitándolos (o editando el fichero) | Bajo (~30 líneas) | Medio-alto: añadirlo luego obliga a quitar los triggers de inmutabilidad para rellenar | **OC5** |
| H6 | motor | Nada impide «optimizar» con `SUM(importe_eur)`: SQLite suma TEXT como REAL (float) | Nulo (regla + prueba) | Errores de céntimo silenciosos | **OC6** |
| H7 | interfaz servidor→motor | 04 llama `Motor.motivo_no_operable(s, cot)` sobre la clase, pero en 02 no es `staticmethod` → `TypeError`. 04 llama `describir(cot)` sin `ahora`. `preparar_orden` devuelve una tupla usada por posición (`args[5]`) | Bajo | Fallos en ejecución | **OC7** |
| H8 | interfaz mercado→motor | El motor acepta cualquier `Cotizacion` como `cambio`: un cambio equivocado quedaría grabado en el libro | Bajo | Medio | **OC8** |
| H9 | web↔servidor | Si Yahoo cuelga, `/api/panel` puede tardar (4+N)×10 s y el temporizador de 30 s amontona peticiones | Trivial | Bajo | **OC9** |
| H10 | rendimiento | Cada panel recorre el libro 2 veces (`valorar({})` para saber símbolos y `valorar(precios)`); el ciclo recorre `_efectivo` por orden pendiente. O(movimientos): con <10.000 son milisegundos | — | Bajo | Entrega 2–3: tabla `cierres` (saldo y posiciones a una fecha + huella del último movimiento incluido), sin tocar el libro |
| H11 | interfaz | `abierto` se calcula al descargar; con la caché de 60 s puede ejecutarse hasta 60 s después del cierre (con precio real). Arreglo: `Cotizacion` con `inicio_sesion`/`fin_sesion` y que decida el motor con su reloj | — | Bajo | Entrega 2 (toca comun+mercado+motor) |
| H12 | mercado | Sin cortacircuitos: con Yahoo caído, cada símbolo espera su timeout una vez por minuto | — | Bajo | Entrega 2 |
| H13 | interfaz | `cambio` solo EUR/USD. Para GBP y otras: `cambio_para(divisa)` → `EUR{divisa}=X` | — | Bajo | Entrega 2 si el usuario lo quiere |
| H14 | esquema | Tabla `instrumentos` (símbolo, ISIN, divisa) para dividendos/splits y cambios de ticker. Nuevos tipos con `INSERT INTO tipos_movimiento` (gracias a OC3) y columnas nuevas con `ALTER TABLE ADD COLUMN` admitiendo NULL (`retencion_eur`, `factor_split`); `cantidad` en texto ya admite fracciones. Mercado: `&events=div,splits` | — | Bajo con OC2–OC3 | Entrega 2 |
| H15 | esquema | Usuarios: tabla `usuarios` + `ALTER TABLE cuentas ADD COLUMN usuario_id INTEGER REFERENCES usuarios(id)` (SQLite lo permite porque el valor por defecto es NULL); filtrar todas las consultas por `cuenta_id`; `clave_cliente TEXT UNIQUE` en órdenes para reintentos desde el móvil | — | Bajo con OC2 y OC4 | Entrega 3 |
| H16 | órdenes | Solo se guarda el último `motivo` de una orden. Si se quiere auditoría: tabla `eventos_orden` | — | Bajo | Entrega 2, si se pide |
| H17 | configuración | La comisión llega por parámetros en cada arranque, sin quedar guardada. El libro guarda la comisión aplicada, así que las cuentas no se alteran | — | Bajo | Entrega 3 (configuración por cuenta) |

---

## OC1 — `mercado.py`: limpiar el ruido de float con `priceHint` (paquete 3)
En `analizar`, tras el paso 4:
1. `ph = meta.get("priceHint")`; si no es `int` (y no `bool`) o no está en `0..8` → `ph = 4 if tipo == "CURRENCY" else 2`
   (calcular `tipo` antes de este paso).
2. `decimales = ph + 2` si la divisa original era `GBp`/`GBX`; si no `ph`.
3. `cuant = Decimal(1).scaleb(-decimales)`; `precio = (Decimal(precio) / divisor).quantize(cuant, ROUND_HALF_UP)`;
   cada punto de la serie igual: `(Decimal(c) / divisor).quantize(cuant, ROUND_HALF_UP)`.
4. Si tras redondear `precio <= 0` → `ErrorMercado(f"Respuesta de Yahoo sin precio para {simbolo}")`; los puntos `<= 0` se saltan.
En `respuesta()` de las pruebas añadir el parámetro `hint=None`; si no es `None`, añadir `,"priceHint":%d` dentro de `meta`.

| # | Entrada | Esperado |
|---|---|---|
| Y16 | AAPL precio `238.10000610351562`, `hint=2` | `str(precio) == "238.10"` |
| Y17 | cierres `("4.499999809265137",)`, `hint=2` | punto `Decimal("4.50")` |
| Y18 | `EURUSD=X` `1.08432102203369`, tipo `CURRENCY`, sin hint | `str(precio) == "1.0843"` |
| Y19 | `VOD.L` `72.5` `GBp`, `hint=2` | `str(precio) == "0.7250"` |
| Y20 | precio `0.001`, `hint=2` | `ErrorMercado` `Respuesta de Yahoo sin precio para AAPL` |
Y1–Y15 siguen en verde (las comparaciones con `Decimal` son numéricas).

## OC2 + OC3 + OC4 + OC5 — `motor.py`: esquema v1 definitivo, migraciones y huellas (paquete 2)
### Sustituir el bloque SQL de 02 por esto
```python
MIGRACIONES: list[list[str]] = [
  [  # 0 -> 1
  "CREATE TABLE cuentas(id INTEGER PRIMARY KEY, nombre TEXT NOT NULL, tipo TEXT NOT NULL, divisa_base TEXT NOT NULL DEFAULT 'EUR', creada TEXT NOT NULL)",
  "CREATE TABLE tipos_movimiento(tipo TEXT PRIMARY KEY)",
  "INSERT INTO tipos_movimiento(tipo) VALUES ('deposito'),('compra'),('venta')",
  """CREATE TABLE ordenes(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cuenta_id INTEGER NOT NULL DEFAULT 1 REFERENCES cuentas(id),
    simbolo TEXT NOT NULL, nombre TEXT NOT NULL,
    lado TEXT NOT NULL CHECK(lado IN ('compra','venta')),
    tipo TEXT NOT NULL CHECK(tipo IN ('mercado','limitada')),
    cantidad TEXT NOT NULL, limite TEXT, divisa TEXT NOT NULL,
    precio_ref TEXT NOT NULL, cambio_ref TEXT NOT NULL, reserva_eur TEXT NOT NULL,
    estado TEXT NOT NULL CHECK(estado IN ('pendiente','ejecutada','cancelada','rechazada','caducada')),
    motivo TEXT NOT NULL, creada TEXT NOT NULL, actualizada TEXT NOT NULL, caduca TEXT NOT NULL,
    CHECK((tipo='limitada') = (limite IS NOT NULL)))""",
  "CREATE INDEX ordenes_pendientes ON ordenes(cuenta_id, id) WHERE estado='pendiente'",
  """CREATE TABLE movimientos(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cuenta_id INTEGER NOT NULL DEFAULT 1 REFERENCES cuentas(id),
    fecha TEXT NOT NULL,
    tipo TEXT NOT NULL REFERENCES tipos_movimiento(tipo),
    orden_id INTEGER UNIQUE REFERENCES ordenes(id),
    simbolo TEXT, nombre TEXT, cantidad TEXT NOT NULL DEFAULT '0',
    precio TEXT, divisa TEXT, cambio TEXT,
    bruto_eur TEXT NOT NULL, comision_eur TEXT NOT NULL, importe_eur TEXT NOT NULL,
    fecha_cotizacion TEXT, fecha_cambio TEXT, fuente TEXT,
    huella TEXT NOT NULL UNIQUE)""",
  "CREATE UNIQUE INDEX un_deposito_por_cuenta ON movimientos(cuenta_id) WHERE tipo='deposito'",
  """CREATE TABLE fotos_intradia(id INTEGER PRIMARY KEY AUTOINCREMENT,
    cuenta_id INTEGER NOT NULL DEFAULT 1 REFERENCES cuentas(id), fecha TEXT NOT NULL,
    patrimonio TEXT NOT NULL, efectivo TEXT NOT NULL, invertido TEXT NOT NULL)""",
  """CREATE TABLE fotos_diarias(cuenta_id INTEGER NOT NULL DEFAULT 1 REFERENCES cuentas(id), dia TEXT NOT NULL,
    fecha TEXT NOT NULL, patrimonio TEXT NOT NULL, efectivo TEXT NOT NULL, invertido TEXT NOT NULL,
    PRIMARY KEY(cuenta_id, dia))""",
  "CREATE TRIGGER mov_sin_update BEFORE UPDATE ON movimientos BEGIN SELECT RAISE(ABORT,'El libro de movimientos es inmutable'); END",
  "CREATE TRIGGER mov_sin_delete BEFORE DELETE ON movimientos BEGIN SELECT RAISE(ABORT,'El libro de movimientos es inmutable'); END",
  """CREATE TRIGGER mov_coherente_con_orden BEFORE INSERT ON movimientos
    WHEN (NEW.tipo IN ('compra','venta')) <> (NEW.orden_id IS NOT NULL)
      OR (NEW.orden_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM ordenes o WHERE o.id=NEW.orden_id
          AND o.estado='pendiente' AND o.lado=NEW.tipo AND o.simbolo=NEW.simbolo
          AND o.cantidad=NEW.cantidad AND o.cuenta_id=NEW.cuenta_id))
    BEGIN SELECT RAISE(ABORT,'Movimiento incoherente con su orden'); END""",
  "CREATE TRIGGER ord_sin_delete BEFORE DELETE ON ordenes BEGIN SELECT RAISE(ABORT,'Las órdenes no se borran'); END",
  "CREATE TRIGGER ord_estado_final BEFORE UPDATE ON ordenes WHEN OLD.estado <> 'pendiente' BEGIN SELECT RAISE(ABORT,'La orden ya está en un estado final'); END",
  """CREATE TRIGGER ord_campos_fijos BEFORE UPDATE ON ordenes
    WHEN NEW.cuenta_id IS NOT OLD.cuenta_id OR NEW.simbolo IS NOT OLD.simbolo OR NEW.lado IS NOT OLD.lado
      OR NEW.tipo IS NOT OLD.tipo OR NEW.cantidad IS NOT OLD.cantidad OR NEW.limite IS NOT OLD.limite
      OR NEW.divisa IS NOT OLD.divisa OR NEW.reserva_eur IS NOT OLD.reserva_eur OR NEW.creada IS NOT OLD.creada
      OR NEW.caduca IS NOT OLD.caduca
    BEGIN SELECT RAISE(ABORT,'Los datos de la orden no se modifican'); END""",
  ],
]
```
Regla para el futuro (escribirla como comentario encima de `MIGRACIONES`): **nunca editar una migración
publicada; añadir otra al final. Las reglas que puedan cambiar van en triggers o tablas de referencia, no en CHECK.**

### `_migrar(self) -> None` (sustituye al `executescript` de `__init__`)
```python
con = self._conectar()
try:
    con.execute("PRAGMA journal_mode=WAL")
    objetivo = len(MIGRACIONES)
    v = con.execute("PRAGMA user_version").fetchone()[0]
    if v > objetivo:
        raise RuntimeError(f"La base de datos es de una versión más nueva del programa (esquema {v}; este programa llega al {objetivo})")
    if v == 0 and con.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchone()[0]:
        raise RuntimeError(f"La base de datos no es de este programa: {self.ruta}")
    if v == objetivo:
        return
    if v >= 1:
        copia = sqlite3.connect(str(self.ruta) + f".v{v}.bak")
        try: con.backup(copia)
        finally: copia.close()
    con.execute("BEGIN IMMEDIATE")
    try:
        v = con.execute("PRAGMA user_version").fetchone()[0]   # otro proceso pudo migrar
        for i in range(v, objetivo):
            for sentencia in MIGRACIONES[i]:
                con.execute(sentencia)
            con.execute(f"PRAGMA user_version = {i + 1}")
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise
finally:
    con.close()
```
(No usar `executescript`: hace COMMIT por su cuenta. `self.ruta` = la ruta recibida, como `str`.)

### `__init__` (sustituye el paso del depósito de 02)
Tras `_migrar()`, en una `_transaccion()`:
`INSERT OR IGNORE INTO cuentas(id,nombre,tipo,divisa_base,creada) VALUES (1,'Cuenta simulada','simulada','EUR',?)` con `iso(reloj())`;
si no hay movimiento `deposito` → `_insertar_movimiento(con, {...})` con el dict del depósito (abajo).

### Huellas encadenadas
```python
CAMPOS_HUELLA = ("cuenta_id","fecha","tipo","orden_id","simbolo","nombre","cantidad","precio","divisa",
                 "cambio","bruto_eur","comision_eur","importe_eur","fecha_cotizacion","fecha_cambio","fuente")
HUELLA_INICIAL = "0" * 64
def huella(anterior: str, m: dict) -> str:
    texto = anterior + "\n" + "\x1f".join("" if m[c] is None else str(m[c]) for c in CAMPOS_HUELLA)
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()
```
- `_insertar_movimiento(con, m: dict) -> int`: `m` trae **las 16 claves** de `CAMPOS_HUELLA` (valores
  ya en texto, `None` donde no aplique; `cuenta_id = 1`). `anterior = SELECT huella FROM movimientos ORDER BY id DESC LIMIT 1`
  o `HUELLA_INICIAL`; inserta las 16 columnas + `huella`; devuelve `lastrowid`. **Única** vía de INSERT en `movimientos`.
- Depósito: `cuenta_id=1, fecha=iso(reloj()), tipo="deposito", cantidad="0", bruto_eur=importe_eur=format(centimos(capital),"f"), comision_eur="0.00"`, resto `None`.
- Ejecución (`evaluar_orden` paso 6): mismos valores que en 02, con `cuenta_id=1` y `orden_id` entero.
- `verificar_libro() -> int | None`: en `_lectura()`, recorrer `ORDER BY id`, recalcular; devolver el
  `id` del primer movimiento cuya `huella` no coincida, o `None`.

### Otros ajustes del motor
- `guardar_foto`: `INSERT INTO fotos_diarias(cuenta_id, dia, fecha, patrimonio, efectivo, invertido) VALUES (1, …) ON CONFLICT(cuenta_id, dia) DO UPDATE SET …`;
  la última intradía se lee con `ORDER BY id DESC LIMIT 1`.
- Las consultas no filtran aún por `cuenta_id` (todo es la cuenta 1). `ordenes()`/`movimientos()` devuelven
  ahora también `cuenta_id` (y `huella` en movimientos); la web las ignora.

### Pruebas nuevas en `test_motor.py`
| # | Acción | Esperado |
|---|---|---|
| M32 | Motor nuevo | `PRAGMA user_version` = 1; `cuentas` = `[(1,"Cuenta simulada","simulada","EUR","2026-12-08T15:00:00Z")]`; no hay ficheros `*.bak` |
| M33 | Abrir dos veces la misma BD | sigue en 1, un solo depósito, sin `*.bak` |
| M34 | BD con `PRAGMA user_version = 99` | `RuntimeError`: `La base de datos es de una versión más nueva del programa (esquema 99; este programa llega al 1)` |
| M35 | BD con `CREATE TABLE orders(x)` y versión 0 | `RuntimeError`: `La base de datos no es de este programa: <ruta>` |
| M36 | `mock.patch.object(motor, "MIGRACIONES", motor.MIGRACIONES + [["CREATE TABLE prueba(x)"]])` y reabrir una BD v1 | versión 2; existe `<ruta>.v1.bak` (en él, versión 1 y sin tabla `prueba`) |
| M37 | Igual con `[["CREATE TABLE prueba(x)", "ESTO NO ES SQL"]]` | `sqlite3.OperationalError`; versión sigue en 1; no existe `prueba` |
| M38 | `INSERT` crudo de un movimiento `tipo='dividendo'` | `sqlite3.DatabaseError` (no está en `tipos_movimiento`) |
| M39 | `INSERT` crudo: compra sin `orden_id`; compra con `orden_id` pendiente y `cantidad` distinta; depósito con `orden_id` | los tres `sqlite3.DatabaseError` `Movimiento incoherente con su orden` |
| M40 | `INSERT` crudo de un 2.º depósito | `sqlite3.DatabaseError` |
| M41 | Motor nuevo (capital por defecto, reloj T0) | huella del depósito = `a681976ffd05f6cf379159aaaf0f626135052eb000c7ada0aeec3df2c6178368` |
| M42 | Tras M1 (compra SAN.MC 10 a 4.50 con `cot` de T0−60 s, ejecutada en T0) | huella de la compra = `520e91dd2d7ce592a1e69aa16a8252407ffe0b97531e428307d960c910052aae`; `verificar_libro()` = `None` |
| M43 | Tras M42, por SQL crudo: `DROP TRIGGER mov_sin_update`; `UPDATE movimientos SET importe_eur='-6.00' WHERE id=2` | `verificar_libro()` = `2` |
M18 y M28 siguen valiendo (ahora el duplicado lo para el trigger de coherencia).

## OC6 — `motor.py`: nada de agregados SQL sobre importes
Regla (comentario en `motor.py`): los importes se suman en Python con `Decimal`; prohibido `SUM`, `TOTAL`, `AVG` en SQL.
| M44 | Leer `motor.py` | `re.search(r"\b(SUM\|TOTAL\|AVG)\s*\(", texto, re.I) is None` |

## OC7 — `servidor.py`: llamadas al motor
1. Llamar siempre por la instancia: `self.motor.normalizar_simbolo(...)` y `self.motor.motivo_no_operable(...)`
   (funciona sea método estático o no). Además, en 02 marcar `motivo_no_operable` como `@staticmethod`.
2. En `App.valoracion`, `describir(cot, self.reloj())`.
3. `preparar_orden` devuelve un dict `{"simbolo","lado","tipo","cantidad","limite","cot","cambio"}`;
   `previsualizar(**d)`, `crear_orden(**d)`, `evaluar_orden(oid, d["cot"], d["cambio"])`. Los nombres de
   parámetro del motor quedan fijados exactamente así.
| S22 | Tras S12, `GET /api/panel` | `posiciones[0].mercado.edad_minutos == 1` y `estado == "en_hora"` |
S20 ya prueba el punto 1.

## OC8 — `motor.py`: validar el cambio
En `_validar` (paso 8) y en `evaluar_orden` (antes del paso 5): si `cambio is not None` y
(`cambio.simbolo != "EURUSD=X"` o `cambio.divisa != "USD"`) → `ValueError("El tipo de cambio no es EUR/USD")`.
| M45 | Comprar AAPL con `cambio = cot("EURUSD=X","1.25","EUR",tipo="CURRENCY")` | `ValueError` `El tipo de cambio no es EUR/USD` |
| M46 | Igual con `cot("GBPUSD=X","1.25","USD",tipo="CURRENCY")` | el mismo `ValueError` |

## OC9 — `web/app.js`: no amontonar recargas
`let cargandoPanel = false;` Al entrar en `cargarPanel()`: si `cargandoPanel` → `return`; si no, `true`,
y en `finally` → `false`. Lo mismo con `cargandoComparativa` en `cargarComparativa()`.
| W14 | Proveedor falso que tarda 40 s; esperar 70 s | en la pestaña Red del navegador nunca hay 2 `/api/panel` a la vez |
