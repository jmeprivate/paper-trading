# Paquete 5 — Pantalla (`web/index.html`, `web/app.js`, `web/style.css`)

> Antes de fusionar, aplicar OC9 de [06](06-revision-interfaces-y-esquema.md).

Solo consume el contrato JSON del [paquete 4](04-servidor.md). Sin librerías, sin CDN, sin fuentes
externas, sin `<style>` ni atributos `style=` (la CSP los bloquea), sin `onclick=` en el HTML.
`app.js` con `"use strict";`, cargado con `<script src="app.js" defer>`.

## Reglas de seguridad y de números
1. Todo texto que venga del servidor se pone con `textContent` o `createTextNode`. **Prohibido**
   `innerHTML`, `outerHTML`, `insertAdjacentHTML`, `document.write`, `eval`, `new Function`.
2. Los importes llegan como texto (`"99954.00"`) y se **formatean como texto** con `formatoNumero`;
   nunca `parseFloat`/`Number` para mostrar ni para calcular dinero. `Number()` solo se usa para
   colocar puntos en los gráficos.
3. Fechas: `new Date(iso).toLocaleString("es-ES")`.

## `index.html` (estructura; los `id` son obligatorios)
```
<header id="aviso-simulacion" class="aviso">  (texto fijo: AVISO del servidor, rellenado desde panel.aviso;
                                              valor inicial en el HTML: "SIMULACIÓN: dinero ficticio.")
<section id="panel">      6 tarjetas: #c-patrimonio #c-efectivo #c-reservado #c-disponible #c-invertido #c-resultado
                           (cada una: <span class="etiqueta">…</span><span class="valor"></span>)
                           <p id="panel-faltan" class="nota"></p>
<section id="indices">    #indices-lista (3 tarjetas) + #cambio-eurusd
<section id="buscar">     <form id="form-buscar"><input id="buscar-simbolo" maxlength="20" placeholder="AAPL o SAN.MC"><button>Buscar</button></form>
                           <div id="ficha" hidden>
                             <h2 id="ficha-nombre"></h2><p id="ficha-precio"></p><p id="ficha-dato" class="nota"></p>
                             <div id="ficha-rangos"> botones data-rango="1d|5d|1mo|6mo|1y|5y" </div>
                             <svg id="ficha-grafico" viewBox="0 0 640 240" role="img"></svg>
                             <p id="ficha-no-operable" class="error" hidden></p>
                             <form id="form-orden">
                               <select id="o-lado"><option value="compra">Comprar</option><option value="venta">Vender</option></select>
                               <select id="o-tipo"><option value="mercado">A mercado</option><option value="limitada">Limitada</option></select>
                               <input id="o-cantidad" inputmode="numeric" maxlength="7">
                               <input id="o-limite" inputmode="decimal" maxlength="13" hidden>
                               <button id="o-revisar">Revisar orden</button>
                             </form>
                             <div id="vista-previa" hidden> <dl id="vp-datos"></dl><ul id="vp-avisos"></ul>
                               <button id="vp-confirmar">Confirmar orden</button><button id="vp-volver">Volver</button></div>
                             <p id="orden-resultado"></p>
                           </div>
<section id="posiciones"> <table id="tabla-posiciones">
<section id="ordenes">    <table id="tabla-ordenes">
<section id="historial">  <table id="tabla-movimientos">
<section id="comparativa"> <p id="comp-aviso" class="nota"></p><svg id="comp-grafico" viewBox="0 0 640 240"></svg><ul id="comp-leyenda"></ul>
<footer>  "Datos: Yahoo Finance (API no documentada), pueden ir retrasados. Simulación sin valor real."
<p id="error-global" class="error" role="alert"></p>
```
`<html lang="es">`, `<meta charset="utf-8">`, `<meta name="viewport" content="width=device-width, initial-scale=1">`,
`<title>Paper trading (simulación)</title>`, `<link rel="stylesheet" href="style.css">`.

## `app.js` — funciones (nombres exactos)
- `api(ruta, cuerpo)`: si `cuerpo === undefined` → `fetch(ruta)`; si no → `fetch(ruta, {method:"POST",
  headers:{"Content-Type":"application/json","X-Paper-Trading":"1"}, body: JSON.stringify(cuerpo)})`.
  `const datos = await r.json()`; si `!r.ok` → `throw new Error(datos.error || ("Error " + r.status))`.
- `formatoNumero(texto, minDecimales = 2)`: `null`/`undefined` → `"—"`. Separar signo `-`, parte
  entera y decimales por `.`; rellenar decimales con `0` hasta `minDecimales`; agrupar la entera de 3 en 3
  con `.`; unir con `,`. `"1234567.5"` → `"1.234.567,50"`; `"-1.00"` → `"-1,00"`; `"4.6000"` → `"4,6000"`.
- `formatoEur(texto)`: `texto == null ? "—" : formatoNumero(texto) + " €"`.
- `textoMercado(m)`: `m == null` → `"No disponible"`. Si no:
  `en_hora` → `"Abierto · hace " + m.edad_minutos + " min"`; `retrasado` → `"Retrasado · hace " + m.edad_minutos + " min"`;
  `cerrado` → `"Cerrado · último dato " + fecha local`. Siempre añadir `" · " + m.fuente`.
- `el(etiqueta, clase, texto)`: crea elemento, asigna `className` y `textContent`.
- `fila(tabla, celdas)`: añade `<tr>` con un `<td>` por celda (texto o nodo).
- `vaciar(nodo)`: `while (nodo.firstChild) nodo.removeChild(nodo.firstChild)`.
- `cargarPanel()`: `GET /api/panel` → rellena tarjetas (`formatoEur`; resultado con clase `positivo` si no
  empieza por `-`, `negativo` si empieza), `#panel-faltan` = `"Sin cotización de: " + faltan.join(", ")` o vacío;
  índices (nombre, `formatoNumero(precio)` + divisa, `textoMercado`, o `error`); `#cambio-eurusd`;
  tabla posiciones: Símbolo · Nombre · Cantidad · Reservadas · Precio medio (€) · Precio (divisa) · Valor (€) ·
  No realizado (€) · Dato (`textoMercado`). Llama también a `cargarOrdenes()` y `cargarMovimientos()`.
- `cargarOrdenes()`: tabla: Id · Fecha · Símbolo · Lado · Tipo · Cantidad · Límite · Reserva (€) · Estado ·
  Motivo · acción. Si `estado === "pendiente"`: botón `Cancelar` → `confirm("¿Cancelar la orden " + id + "?")`
  → `api("/api/ordenes/" + id + "/cancelar", {})` → `cargarPanel()`.
- `cargarMovimientos()`: tabla: Fecha · Tipo · Símbolo · Cantidad · Precio · Divisa · Cambio · Bruto (€) ·
  Comisión (€) · Importe (€) · Hora del dato.
- `buscar(simbolo)`: `GET /api/cotizacion?simbolo=` + `encodeURIComponent(simbolo.trim().toUpperCase())` →
  muestra `#ficha`, nombre, precio + divisa, `textoMercado`; si `!operable`: muestra `#ficha-no-operable`
  con `motivo_no_operable` y oculta `#form-orden`; si no, al revés. Luego `cargarSerie(simbolo, "1mo")`.
- `cargarSerie(simbolo, rango)`: `GET /api/serie?...` → `dibujarLineas(svg, [{nombre, puntos}], "precio")`.
- `dibujarLineas(svg, series, modo)`: ver algoritmo abajo.
- `leerOrden()`: `{simbolo, lado, tipo, cantidad: #o-cantidad.value.trim()}`; si `tipo === "limitada"`
  añade `limite: #o-limite.value.trim().replace(",", ".")`. (Siempre texto, nunca número.)
- `revisar()`: `api("/api/ordenes/vista-previa", leerOrden())` → rellena `#vp-datos` con pares `<dt>/<dd>`:
  Operación (`Compra`/`Venta` + `a mercado`/`limitada`), Cantidad, Precio de referencia (`formatoNumero` + divisa),
  Límite (si hay), Cambio EUR/USD (si divisa USD, `formatoNumero(cambio_ref, 4)`), Importe actual
  (`bruto_actual_eur`), Comisión, Importe estimado, Reserva, Disponible antes, Disponible después,
  Acciones libres (si venta), Estado (`"Se ejecutaría ahora"` o `motivo_espera`). `#vp-avisos` = un `<li>`
  por aviso. Muestra `#vista-previa` y oculta `#form-orden`.
- `confirmar()`: deshabilita `#vp-confirmar` (evita doble envío); `api("/api/ordenes", leerOrden())` →
  `#orden-resultado` = `"Orden " + id + ": " + estado + " — " + motivo`; oculta vista previa, muestra
  formulario, `cargarPanel()`; rehabilita el botón en `finally`.
- `cargarComparativa()`: `GET /api/comparativa` → `#comp-aviso` = `aviso` (+ `" " + mensaje` si hay);
  `dibujarLineas(svg, series con puntos no vacíos, "base100")`; leyenda: un `<li>` por serie con su color
  (clase `serie-0..3`) y, si `error`, `nombre + ": no disponible (" + error + ")"`.
- Errores de cualquier llamada → `#error-global.textContent = e.message` (y se borra en el siguiente éxito).
- Arranque (`DOMContentLoaded`): enlazar eventos (`submit` con `preventDefault`), `#o-tipo` `change` →
  mostrar/ocultar `#o-limite`; `cargarPanel()` ahora y cada 30 000 ms; `cargarComparativa()` ahora y
  cada 600 000 ms.

## Algoritmo `dibujarLineas(svg, series, modo)`
1. `vaciar(svg)`. Márgenes: izq 64, der 8, sup 8, inf 24; área 640×240.
2. Convertir cada punto `[fecha, valor]` a `{t: Date.parse(fecha), v: Number(valor)}` (solo geometría).
   Si no hay ningún punto → texto centrado `"Sin datos"` y salir.
3. `tMin/tMax`, `vMin/vMax` de todos los puntos. Si `tMin === tMax` → `tMax = tMin + 1`.
   Si `vMin === vMax` → `vMin -= 1; vMax += 1`. Holgura: `h = (vMax - vMin) * 0.05`; `vMin -= h; vMax += h`.
4. `x(t) = 64 + (t - tMin) / (tMax - tMin) * (640 - 72)`; `y(v) = 8 + (vMax - v) / (vMax - vMin) * (240 - 32)`.
5. Por serie `i`: `<polyline class="serie-i" fill="none" points="x,y x,y …">` (coordenadas con 1 decimal).
   **No** unir huecos inventando puntos: se dibuja lo que hay.
6. Eje Y: 3 `<text>` (vMax, medio, vMin sin holgura) con `formatoNumero(valor.toFixed(2))` en x=60,
   `text-anchor="end"`. Eje X: fecha local corta del primer y último punto en y=236.
7. Si `modo === "base100"`: línea discontinua horizontal en `y(100)` con clase `base100`.
Todo con `document.createElementNS("http://www.w3.org/2000/svg", …)` y `textContent`.

## `style.css` (mínimo exigido)
- `.aviso`: posición `sticky; top: 0`, fondo `#fff3cd`, borde inferior `#b58100`, texto en negrita.
- Tarjetas en `display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr))`.
- `.positivo { color: #1a7f37 }`, `.negativo { color: #d1242f }`, `.error { color: #d1242f }`, `.nota { color: #555; font-size: .85em }`.
- `.serie-0 { stroke: #1f6feb }`, `.serie-1 { stroke: #d1242f }`, `.serie-2 { stroke: #1a7f37 }`,
  `.serie-3 { stroke: #9a6700 }` (`stroke-width: 2`), `.base100 { stroke: #999; stroke-dasharray: 4 4 }`;
  los `li.serie-N` llevan un cuadrado de su color con `::before`.
- Tablas con `overflow-x: auto` en su contenedor; tipografía del sistema (`system-ui`).

## Criterios de aceptación (manuales + búsquedas; con `servidor.py` y un proveedor falso o Yahoo real)
| # | Comprobación | Esperado |
|---|---|---|
| W1 | Buscar `innerHTML\|outerHTML\|insertAdjacentHTML\|eval(\|new Function\|parseFloat` en `web/` | 0 resultados |
| W2 | Buscar `http://\|https://` en `web/` (salvo el espacio de nombres SVG en `app.js`) | 0 resultados |
| W3 | Buscar `style=\|<style\|onclick=` en `index.html` | 0 resultados |
| W4 | Consola del navegador al cargar | sin errores de CSP ni de JS |
| W5 | Panel recién creado | Patrimonio `100.000,00 €`, Efectivo `100.000,00 €`, Reservado `0,00 €` |
| W6 | Buscar `^IBEX` | ficha con gráfico; aviso `Ticker no válido: «^IBEX»`; sin formulario de orden |
| W7 | Buscar `SAN.MC`, comprar 10 a mercado, Revisar | vista previa con Importe estimado, Reserva y avisos; nada creado hasta pulsar Confirmar |
| W8 | Confirmar con mercado cerrado | orden `pendiente` con motivo `Esperando: mercado cerrado` y botón Cancelar; Reservado > 0 |
| W9 | Cancelar | orden `cancelada`; Reservado vuelve a `0,00 €` |
| W10 | Parar la red (proveedor caído) | el panel sigue mostrando la cuenta; índices `No disponible`; aviso global sin romper la página |
| W11 | Nombre de empresa con `<b>x</b>` en el proveedor falso | se ve el texto literal, no negrita |
| W12 | Comparativa | 4 líneas o menos, leyenda, línea base 100 y aviso de divisa/índices de precio |
| W13 | Doble clic rápido en Confirmar | una sola orden creada |
