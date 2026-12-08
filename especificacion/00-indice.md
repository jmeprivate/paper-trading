# Paper trading — especificación de la entrega 1

Manda [`../../../fases/06-diseno-paper-trading-y-equipo.md`](../../../fases/06-diseno-paper-trading-y-equipo.md).
Estos ficheros la concretan hasta el punto de no dejar decisiones al desarrollador. Si algo no está
escrito aquí, **pregunta; no improvises**.

## Arquitectura

```
web/ (HTML+JS+CSS) --fetch JSON--> servidor.py (http.server, 127.0.0.1)
                                     |-- App: orquesta, hilo de 60 s, fotos
                                     |-- motor.py   (SQLite, libro inmutable, órdenes, reservas)
                                     |-- mercado.py (Yahoo v8/chart, caché 60 s)
                                     `-- comun.py   (Decimal, fechas, errores, Cotizacion)
```
- `motor.py` no hace red: recibe objetos `Cotizacion` ya construidos. `mercado.py` no toca la BD.
- Todo el dinero y precio es `Decimal`; en SQLite y en JSON viaja como **texto**. `float` prohibido.
- Imports planos (`from comun import ...`). Las pruebas se ejecutan desde la carpeta
  `paper-trading/` con `python -m unittest -v`.

## Orden de los paquetes

| # | Paquete | Ficheros | Depende de |
|---|---|---|---|
| 1 | [Común y limpieza](01-comun.md) | `comun.py`, `test_comun.py` | — |
| 2 | [Motor contable](02-motor.md) | `motor.py`, `test_motor.py` | 1 |
| 3 | [Mercado (Yahoo)](03-mercado.md) | `mercado.py`, `test_mercado.py` | 1 (puede ir en paralelo con 2) |
| 4 | [Servidor y README](04-servidor.md) | `servidor.py`, `test_servidor.py`, `README.md` | 1, 2, 3 |
| 5 | [Pantalla web](05-web.md) | `web/index.html`, `web/app.js`, `web/style.css` | contrato JSON del 4 |
| 6 | [Revisión de interfaces y esquema](06-revision-interfaces-y-esquema.md) | órdenes de cambio OC1–OC9 | aplicar antes de fusionar |

Cada paquete termina con **todas** sus pruebas en verde y sin tocar ficheros de otro paquete.

## Reglas comunes a todos los paquetes
1. Python 3.12, solo biblioteca estándar. HTML/CSS/JS sin librerías, sin CDN, sin URLs externas.
2. Textos visibles y mensajes de error en español, **literales** como aparecen en la especificación.
3. Pruebas: `unittest`, sin red (nunca instanciar `mercado.Yahoo` sin `descargar` falso), BD en
   `tempfile.TemporaryDirectory()` (nunca dentro del repo), reloj inyectado (nunca la hora real).
4. Sin datos personales, sin recomendaciones de inversión, sin conexión con brókeres.
5. Prohibido: `float` para importes/precios/cantidades, `eval`, `innerHTML` con datos externos,
   abrir navegador o ventanas, escuchar fuera de `127.0.0.1`.

## Instante fijo usado en todas las pruebas
`T0 = datetime(2026, 12, 8, 15, 0, 0, tzinfo=timezone.utc)` → epoch `1796742000`.

## Decisiones tomadas (a confirmar por el usuario)
1. Se **reescribe** desde cero: el código actual mezcla divisas y reservas y le falta `mercado.py`.
2. GBp/GBP (p. ej. `VOD.L`): se muestra convertido a GBP pero **no se opera** (solo EUR y USD).
3. Solo instrumentos `EQUITY`; ETF, índices y divisas no se operan.
4. Caducidad de órdenes pendientes: 30 días naturales desde su creación (configurable).
5. Reserva de compra con 5 % de margen (mercado y USD); límite en EUR sin margen.
6. Foto diaria por día **UTC** (Windows no trae zonas horarias sin el paquete `tzdata`).
7. Límite de 60 s por (símbolo, rango); la cotización reutiliza cualquier rango pedido hace < 60 s.
8. Precio medio en EUR incluyendo la comisión de compra (método de coste medio).
