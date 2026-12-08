"use strict";

async function api(ruta, cuerpo) {
  const r = cuerpo === undefined ? await fetch(ruta) : await fetch(ruta, {method:"POST", headers:{"Content-Type":"application/json","X-Paper-Trading":"1"}, body:JSON.stringify(cuerpo)});
  const datos = await r.json();
  if (!r.ok) throw new Error(datos.error || ("Error " + r.status));
  document.getElementById("error-global").textContent = "";
  return datos;
}
function formatoNumero(texto, minDecimales = 2) {
  if (texto == null) return "—";
  let s = String(texto), signo = "";
  if (s.startsWith("-")) { signo = "-"; s = s.slice(1); }
  const partes = s.split("."), entera = partes[0], decimales = (partes[1] || "").padEnd(minDecimales, "0");
  return signo + entera.replace(/\B(?=(\d{3})+(?!\d))/g, ".") + (decimales ? "," + decimales : "");
}
function formatoEur(texto) { return texto == null ? "—" : formatoNumero(texto) + " €"; }
function textoMercado(m) {
  if (m == null) return "No disponible";
  let t = m.estado === "en_hora" ? "Abierto · hace " + m.edad_minutos + " min" : m.estado === "retrasado" ? "Retrasado · hace " + m.edad_minutos + " min" : "Cerrado · último dato " + new Date(m.fecha).toLocaleString("es-ES");
  return t + " · " + m.fuente;
}
function el(etiqueta, clase, texto) { const n = document.createElement(etiqueta); n.className = clase; n.textContent = texto == null ? "" : String(texto); return n; }
function fila(tabla, celdas) { const tr = document.createElement("tr"); celdas.forEach(c => { const td = document.createElement("td"); if (c instanceof Node) td.appendChild(c); else td.textContent = c == null ? "—" : String(c); tr.appendChild(td); }); tabla.appendChild(tr); }
function vaciar(nodo) { while (nodo.firstChild) nodo.removeChild(nodo.firstChild); }
function precioMercado(m) { return m ? formatoNumero(m.precio) + " " + m.divisa : "—"; }
function fijarTarjeta(id, texto) { document.querySelector("#" + id + " .valor").textContent = texto; }
let cargandoPanel = false;
async function cargarPanel() {
  if (cargandoPanel) return;
  cargandoPanel = true;
  try {
    const d = await api("/api/panel"), c = d.cuenta;
    document.getElementById("aviso-simulacion").textContent = d.aviso;
    fijarTarjeta("c-patrimonio", formatoEur(c.patrimonio)); fijarTarjeta("c-efectivo", formatoEur(c.efectivo)); fijarTarjeta("c-reservado", formatoEur(c.reservado)); fijarTarjeta("c-disponible", formatoEur(c.disponible)); fijarTarjeta("c-invertido", formatoEur(c.invertido));
    const res = document.querySelector("#c-resultado .valor"); res.textContent = formatoEur(c.resultado); res.className = "valor " + (c.resultado == null || !String(c.resultado).startsWith("-") ? "positivo" : "negativo");
    document.getElementById("panel-faltan").textContent = d.faltan.length ? "Sin cotización de: " + d.faltan.join(", ") : "";
    const il = document.getElementById("indices-lista"); vaciar(il);
    d.indices.forEach(x => { const card = el("div", "tarjeta", ""); card.appendChild(el("strong", "", x.nombre)); card.appendChild(el("span", "", x.mercado ? precioMercado(x.mercado) : (x.error || "No disponible"))); card.appendChild(el("span", "nota", textoMercado(x.mercado))); il.appendChild(card); });
    const ch = document.getElementById("cambio-eurusd"); vaciar(ch); ch.appendChild(el("strong", "", d.cambio.nombre)); ch.appendChild(el("span", "", d.cambio.mercado ? precioMercado(d.cambio.mercado) : (d.cambio.error || "No disponible"))); ch.appendChild(el("span", "nota", textoMercado(d.cambio.mercado)));
    const tb = document.querySelector("#tabla-posiciones tbody"); vaciar(tb);
    d.posiciones.forEach(p => fila(tb, [p.simbolo,p.nombre,p.cantidad,p.reservadas,formatoEur(p.precio_medio_eur),p.precio == null ? "—" : formatoNumero(p.precio) + " " + p.divisa,formatoEur(p.valor_eur),formatoEur(p.no_realizado_eur),textoMercado(p.mercado)]));
    await cargarOrdenes(); await cargarMovimientos();
  } catch (e) { document.getElementById("error-global").textContent = e.message; } finally { cargandoPanel = false; }
}
async function cargarOrdenes() {
  try { const d = await api("/api/ordenes"), tb = document.querySelector("#tabla-ordenes tbody"); vaciar(tb);
    d.ordenes.forEach(o => { let accion = ""; if (o.estado === "pendiente") { const b = el("button", "", "Cancelar"); b.type = "button"; b.addEventListener("click", async () => { if (!confirm("¿Cancelar la orden " + o.id + "?")) return; try { await api("/api/ordenes/" + o.id + "/cancelar", {}); await cargarPanel(); } catch(e) { document.getElementById("error-global").textContent = e.message; } }); accion = b; }
      fila(tb,[o.id,new Date(o.creada).toLocaleString("es-ES"),o.simbolo,o.lado,o.tipo,o.cantidad,o.limite == null ? "—" : formatoNumero(o.limite),formatoEur(o.reserva_eur),o.estado,o.motivo,accion]); });
  } catch(e) { document.getElementById("error-global").textContent = e.message; }
}
async function cargarMovimientos() {
  try { const d = await api("/api/movimientos"), tb = document.querySelector("#tabla-movimientos tbody"); vaciar(tb);
    d.movimientos.forEach(m => fila(tb,[new Date(m.fecha).toLocaleString("es-ES"),m.tipo,m.simbolo,m.cantidad,m.precio == null ? "—" : formatoNumero(m.precio),m.divisa,m.cambio == null ? "—" : formatoNumero(m.cambio,4),formatoEur(m.bruto_eur),formatoEur(m.comision_eur),formatoEur(m.importe_eur),m.fecha_cotizacion ? new Date(m.fecha_cotizacion).toLocaleString("es-ES") : "—"]));
  } catch(e) { document.getElementById("error-global").textContent = e.message; }
}
let simboloActual = "";
let ordenPrevisualizada = null;
let revisionPrevia = 0;
function descartarVistaPrevia() { ordenPrevisualizada=null;revisionPrevia++;document.getElementById("vista-previa").hidden=true; }
async function buscar(simbolo) {
  descartarVistaPrevia();
  try { const s = simbolo.trim().toUpperCase(), d = await api("/api/cotizacion?simbolo=" + encodeURIComponent(s)); simboloActual = d.simbolo;
    document.getElementById("ficha").hidden = false; document.getElementById("ficha-nombre").textContent = d.nombre; document.getElementById("ficha-precio").textContent = precioMercado(d.mercado); document.getElementById("ficha-dato").textContent = textoMercado(d.mercado);
    const no = document.getElementById("ficha-no-operable"), fo = document.getElementById("form-orden"); no.hidden = !!d.operable; no.textContent = d.operable ? "" : d.motivo_no_operable; fo.hidden = !d.operable;
    await cargarSerie(d.simbolo,"1mo");
  } catch(e) { document.getElementById("error-global").textContent = e.message; }
}
async function cargarSerie(simbolo, rango) { try { const d = await api("/api/serie?simbolo=" + encodeURIComponent(simbolo) + "&rango=" + encodeURIComponent(rango)); dibujarLineas(document.getElementById("ficha-grafico"),[{nombre:simbolo,puntos:d.puntos}],"precio"); } catch(e) { document.getElementById("error-global").textContent = e.message; } }
function dibujarLineas(svg, series, modo) {
  vaciar(svg); const puntos = series.flatMap(s => s.puntos.map(p => ({t:Date.parse(p[0]),v:Number(p[1]),serie:s}))).filter(p => Number.isFinite(p.t) && Number.isFinite(p.v));
  if (!puntos.length) { const t=document.createElementNS("http://www.w3.org/2000/svg","text"); t.setAttribute("x","320");t.setAttribute("y","120");t.setAttribute("text-anchor","middle");t.textContent="Sin datos";svg.appendChild(t);return; }
  const ts=puntos.map(p=>p.t), vs=puntos.map(p=>p.v); let tMin=Math.min(...ts),tMax=Math.max(...ts),vMin=Math.min(...vs),vMax=Math.max(...vs); if(tMin===tMax)tMax=tMin+1;if(vMin===vMax){vMin-=1;vMax+=1;} const originalMin=vMin,originalMax=vMax,h=(vMax-vMin)*.05;vMin-=h;vMax+=h;
  const x=t=>64+(t-tMin)/(tMax-tMin)*(640-72), y=v=>8+(vMax-v)/(vMax-vMin)*(240-32);
  series.forEach((s,i)=>{const ps=s.puntos.map(p=>({t:Date.parse(p[0]),v:Number(p[1])})).filter(p=>Number.isFinite(p.t)&&Number.isFinite(p.v));if(!ps.length)return;const line=document.createElementNS("http://www.w3.org/2000/svg","polyline");line.setAttribute("class","serie-"+i);line.setAttribute("fill","none");line.setAttribute("points",ps.map(p=>x(p.t).toFixed(1)+","+y(p.v).toFixed(1)).join(" "));svg.appendChild(line);});
  [vMax-h,(originalMin+originalMax)/2,vMin+h].forEach(v=>{const t=document.createElementNS("http://www.w3.org/2000/svg","text");t.setAttribute("x","60");t.setAttribute("y",String(y(v)));t.setAttribute("text-anchor","end");t.textContent=formatoNumero(v.toFixed(2));svg.appendChild(t);});
  [tMin,tMax].forEach((t,i)=>{const n=document.createElementNS("http://www.w3.org/2000/svg","text");n.setAttribute("x",String(i?632:64));n.setAttribute("y","236");n.setAttribute("text-anchor",i?"end":"start");n.textContent=new Date(t).toLocaleDateString("es-ES");svg.appendChild(n);});
  if(modo==="base100"){const l=document.createElementNS("http://www.w3.org/2000/svg","line");l.setAttribute("class","base100");l.setAttribute("x1","64");l.setAttribute("x2","632");l.setAttribute("y1",String(y(100)));l.setAttribute("y2",String(y(100)));svg.appendChild(l);}
}
function leerOrden() { const tipo=document.getElementById("o-tipo").value, datos={simbolo:simboloActual,lado:document.getElementById("o-lado").value,tipo,cantidad:document.getElementById("o-cantidad").value.trim()};if(tipo==="limitada")datos.limite=document.getElementById("o-limite").value.trim().replace(",",".");return datos; }
function mostrarPar(dl, etiqueta, valor) { dl.appendChild(el("dt","",etiqueta)); dl.appendChild(el("dd","",valor)); }
async function revisar() {
  const datos=Object.freeze({...leerOrden()}), revision=++revisionPrevia;ordenPrevisualizada=null;
  try { const d=await api("/api/ordenes/vista-previa",datos);if(revision!==revisionPrevia)return;ordenPrevisualizada=datos;const dl=document.getElementById("vp-datos"), ul=document.getElementById("vp-avisos");vaciar(dl);vaciar(ul);
    mostrarPar(dl,"Operación",(d.lado==="compra"?"Compra":"Venta")+" · "+(d.tipo==="mercado"?"a mercado":"limitada"));mostrarPar(dl,"Cantidad",d.cantidad);mostrarPar(dl,"Precio de referencia",formatoNumero(d.precio_ref)+" "+d.divisa);
    if(d.limite!=null)mostrarPar(dl,"Límite",formatoNumero(d.limite)+" "+d.divisa);if(d.divisa==="USD")mostrarPar(dl,"Cambio EUR/USD",formatoNumero(d.cambio_ref,4));
    [["Importe actual",d.bruto_actual_eur],["Comisión",d.comision_eur],["Importe estimado",d.importe_estimado_eur],["Reserva",d.reserva_eur],["Disponible antes",d.disponible_antes_eur],["Disponible después",d.disponible_despues_eur]].forEach(x=>mostrarPar(dl,x[0],formatoEur(x[1])));
    if(d.lado==="venta")mostrarPar(dl,"Acciones libres",d.acciones_libres);mostrarPar(dl,"Estado",d.ejecutable_ahora?"Se ejecutaría ahora":d.motivo_espera);(d.avisos||[]).forEach(a=>ul.appendChild(el("li","",a)));
    document.getElementById("vista-previa").hidden=false;document.getElementById("form-orden").hidden=true;
  } catch(e) { document.getElementById("error-global").textContent=e.message; }
}
async function confirmar() { const b=document.getElementById("vp-confirmar");if(b.disabled||!ordenPrevisualizada)return;b.disabled=true;try{const d=await api("/api/ordenes",{...ordenPrevisualizada}),o=d.orden;ordenPrevisualizada=null;document.getElementById("orden-resultado").textContent="Orden "+o.id+": "+o.estado+" — "+(o.motivo||"");document.getElementById("vista-previa").hidden=true;document.getElementById("form-orden").hidden=false;await cargarPanel();}catch(e){document.getElementById("error-global").textContent=e.message;}finally{b.disabled=false;} }
let cargandoComparativa = false;
async function cargarComparativa() { if(cargandoComparativa)return;cargandoComparativa=true;try {const d=await api("/api/comparativa");document.getElementById("comp-aviso").textContent=d.aviso+(d.mensaje?" "+d.mensaje:"");const s=d.series||[];dibujarLineas(document.getElementById("comp-grafico"),s.filter(x=>x.puntos.length),"base100");const ul=document.getElementById("comp-leyenda");vaciar(ul);s.forEach((x,i)=>ul.appendChild(el("li","serie-"+i,x.nombre+(x.error?": no disponible ("+x.error+")":""))));}catch(e){document.getElementById("error-global").textContent=e.message;}finally{cargandoComparativa=false;} }
document.addEventListener("DOMContentLoaded",()=>{
  document.getElementById("form-buscar").addEventListener("submit",e=>{e.preventDefault();buscar(document.getElementById("buscar-simbolo").value);});
  document.getElementById("form-orden").addEventListener("submit",e=>{e.preventDefault();revisar();});
  document.getElementById("form-orden").addEventListener("input",descartarVistaPrevia);document.getElementById("form-orden").addEventListener("change",descartarVistaPrevia);
  document.getElementById("o-tipo").addEventListener("change",e=>{document.getElementById("o-limite").hidden=e.target.value!=="limitada";});
  document.querySelectorAll("#ficha-rangos [data-rango]").forEach(b=>b.addEventListener("click",()=>cargarSerie(simboloActual,b.dataset.rango)));
  document.getElementById("vp-confirmar").addEventListener("click",confirmar);document.getElementById("vp-volver").addEventListener("click",()=>{descartarVistaPrevia();document.getElementById("form-orden").hidden=false;});
  cargarPanel();setInterval(cargarPanel,30000);cargarComparativa();setInterval(cargarComparativa,600000);
});
