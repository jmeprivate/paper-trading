from __future__ import annotations

import re
import hashlib
import sqlite3
import threading
import hashlib
from contextlib import contextmanager
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP

from comun import (ErrorValidacion, ErrorMercado, Cotizacion, ahora_utc, a_decimal,
                   centimos, iso, desde_iso, edad_segundos, minutos_arriba,
                   texto_numero, texto_eur)

TICKER_OPERABLE = re.compile(r"^[A-Z0-9][A-Z0-9.\-]{0,14}$")
DIVISAS_OPERABLES = ("EUR", "USD")
MAX_CANTIDAD = 1_000_000
RE_CANTIDAD = re.compile(r"^[0-9]{1,7}$")
RE_LIMITE = re.compile(r"^[0-9]{1,7}(\.[0-9]{1,4})?$")
MINUTOS_ENTRE_FOTOS = 15
# Los importes se suman en Python con Decimal; no usar SUM, TOTAL ni AVG en SQL.
AVISO_PRECIO = "Se usa el último precio publicado; no hay horquilla compra/venta ni deslizamiento simulado."
AVISO_CAMBIO = "Importe convertido de USD a EUR con el cambio EUR/USD {cambio}; al ejecutarse se usará el cambio de ese momento."
AVISO_MARGEN = "Se reserva un {pct} % extra por si el precio o el cambio suben antes de ejecutarse."
MOTIVO_EJECUTADA = "Ejecutada al último precio disponible (sin horquilla compra/venta)"

# Nunca editar una migración publicada; añadir otra al final. Las reglas que puedan cambiar van en triggers o tablas de referencia, no en CHECK.
CAMPOS_HUELLA = ("cuenta_id","fecha","tipo","orden_id","simbolo","nombre","cantidad","precio","divisa","cambio","bruto_eur","comision_eur","importe_eur","fecha_cotizacion","fecha_cambio","fuente")
HUELLA_INICIAL = "0" * 64

def huella(anterior: str, m: dict) -> str:
    texto = anterior + "\n" + "\x1f".join("" if m[c] is None else str(m[c]) for c in CAMPOS_HUELLA)
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()

MIGRACIONES: list[list[str]] = [[
"CREATE TABLE cuentas(id INTEGER PRIMARY KEY, nombre TEXT NOT NULL, tipo TEXT NOT NULL, divisa_base TEXT NOT NULL DEFAULT 'EUR', creada TEXT NOT NULL)",
"CREATE TABLE tipos_movimiento(tipo TEXT PRIMARY KEY)",
"INSERT INTO tipos_movimiento(tipo) VALUES ('deposito'),('compra'),('venta')",
'''CREATE TABLE ordenes(id INTEGER PRIMARY KEY AUTOINCREMENT, cuenta_id INTEGER NOT NULL DEFAULT 1 REFERENCES cuentas(id), simbolo TEXT NOT NULL, nombre TEXT NOT NULL, lado TEXT NOT NULL CHECK(lado IN ('compra','venta')), tipo TEXT NOT NULL CHECK(tipo IN ('mercado','limitada')), cantidad TEXT NOT NULL, limite TEXT, divisa TEXT NOT NULL, precio_ref TEXT NOT NULL, cambio_ref TEXT NOT NULL, reserva_eur TEXT NOT NULL, estado TEXT NOT NULL CHECK(estado IN ('pendiente','ejecutada','cancelada','rechazada','caducada')), motivo TEXT NOT NULL, creada TEXT NOT NULL, actualizada TEXT NOT NULL, caduca TEXT NOT NULL, CHECK((tipo='limitada') = (limite IS NOT NULL)))''',
"CREATE INDEX ordenes_pendientes ON ordenes(cuenta_id, id) WHERE estado='pendiente'",
'''CREATE TABLE movimientos(id INTEGER PRIMARY KEY AUTOINCREMENT, cuenta_id INTEGER NOT NULL DEFAULT 1 REFERENCES cuentas(id), fecha TEXT NOT NULL, tipo TEXT NOT NULL REFERENCES tipos_movimiento(tipo), orden_id INTEGER UNIQUE REFERENCES ordenes(id), simbolo TEXT, nombre TEXT, cantidad TEXT NOT NULL DEFAULT '0', precio TEXT, divisa TEXT, cambio TEXT, bruto_eur TEXT NOT NULL, comision_eur TEXT NOT NULL, importe_eur TEXT NOT NULL, fecha_cotizacion TEXT, fecha_cambio TEXT, fuente TEXT, huella TEXT NOT NULL UNIQUE)''',
"CREATE UNIQUE INDEX un_deposito_por_cuenta ON movimientos(cuenta_id) WHERE tipo='deposito'",
'''CREATE TABLE fotos_intradia(id INTEGER PRIMARY KEY AUTOINCREMENT, cuenta_id INTEGER NOT NULL DEFAULT 1 REFERENCES cuentas(id), fecha TEXT NOT NULL, patrimonio TEXT NOT NULL, efectivo TEXT NOT NULL, invertido TEXT NOT NULL)''',
'''CREATE TABLE fotos_diarias(cuenta_id INTEGER NOT NULL DEFAULT 1 REFERENCES cuentas(id), dia TEXT NOT NULL, fecha TEXT NOT NULL, patrimonio TEXT NOT NULL, efectivo TEXT NOT NULL, invertido TEXT NOT NULL, PRIMARY KEY(cuenta_id,dia))''',
"CREATE TRIGGER mov_sin_update BEFORE UPDATE ON movimientos BEGIN SELECT RAISE(ABORT,'El libro de movimientos es inmutable'); END",
"CREATE TRIGGER mov_sin_delete BEFORE DELETE ON movimientos BEGIN SELECT RAISE(ABORT,'El libro de movimientos es inmutable'); END",
'''CREATE TRIGGER mov_coherente_con_orden BEFORE INSERT ON movimientos WHEN (NEW.tipo IN ('compra','venta')) <> (NEW.orden_id IS NOT NULL) OR (NEW.orden_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM ordenes o WHERE o.id=NEW.orden_id AND o.estado='pendiente' AND o.lado=NEW.tipo AND o.simbolo=NEW.simbolo AND o.cantidad=NEW.cantidad AND o.cuenta_id=NEW.cuenta_id)) BEGIN SELECT RAISE(ABORT,'Movimiento incoherente con su orden'); END''',
"CREATE TRIGGER ord_sin_delete BEFORE DELETE ON ordenes BEGIN SELECT RAISE(ABORT,'Las órdenes no se borran'); END",
"CREATE TRIGGER ord_estado_final BEFORE UPDATE ON ordenes WHEN OLD.estado <> 'pendiente' BEGIN SELECT RAISE(ABORT,'La orden ya está en un estado final'); END",
'''CREATE TRIGGER ord_campos_fijos BEFORE UPDATE ON ordenes WHEN NEW.cuenta_id IS NOT OLD.cuenta_id OR NEW.simbolo IS NOT OLD.simbolo OR NEW.lado IS NOT OLD.lado OR NEW.tipo IS NOT OLD.tipo OR NEW.cantidad IS NOT OLD.cantidad OR NEW.limite IS NOT OLD.limite OR NEW.divisa IS NOT OLD.divisa OR NEW.reserva_eur IS NOT OLD.reserva_eur OR NEW.creada IS NOT OLD.creada OR NEW.caduca IS NOT OLD.caduca BEGIN SELECT RAISE(ABORT,'Los datos de la orden no se modifican'); END'''
]]
class Motor:
    def __init__(self, ruta_bd, *, capital_inicial="100000.00", comision_pct="0", comision_min="1.00",
                 margen_reserva="0.05", caducidad_dias=30, reloj=ahora_utc):
        self.ruta_bd = str(ruta_bd)
        self.capital = a_decimal(capital_inicial)
        self.comision_pct = a_decimal(comision_pct)
        self.comision_min = a_decimal(comision_min)
        self.margen_reserva = a_decimal(margen_reserva)
        self.caducidad_dias = caducidad_dias
        self.reloj = reloj
        self._lock = threading.RLock()
        self._migrar()
        with self._transaccion() as con:
            con.execute("INSERT OR IGNORE INTO cuentas(id,nombre,tipo,divisa_base,creada) VALUES (1,'Cuenta simulada','simulada','EUR',?)", (iso(self.reloj()),))
            if con.execute("SELECT 1 FROM movimientos WHERE tipo='deposito'").fetchone() is None:
                cap = format(centimos(self.capital), 'f')
                self._insertar_movimiento(con, dict(cuenta_id=1, fecha=iso(self.reloj()), tipo='deposito', orden_id=None,
                    simbolo=None,nombre=None,cantidad='0',precio=None,divisa=None,cambio=None,bruto_eur=cap,
                    comision_eur='0.00',importe_eur=cap,fecha_cotizacion=None,fecha_cambio=None,fuente=None))

    def _migrar(self) -> None:
        con = self._conectar()
        try:
            con.execute("PRAGMA journal_mode=WAL")
            objetivo = len(MIGRACIONES)
            v = con.execute("PRAGMA user_version").fetchone()[0]
            if v > objetivo:
                raise RuntimeError(f"La base de datos es de una versión más nueva del programa (esquema {v}; este programa llega al {objetivo})")
            if v == 0 and con.execute("SELECT count(*) FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchone()[0]:
                raise RuntimeError(f"La base de datos no es de este programa: {self.ruta_bd}")
            if v == objetivo:
                return
            if v >= 1:
                copia = sqlite3.connect(str(self.ruta_bd) + f".v{v}.bak")
                try: con.backup(copia)
                finally: copia.close()
            con.execute("BEGIN IMMEDIATE")
            try:
                v = con.execute("PRAGMA user_version").fetchone()[0]
                for i in range(v, objetivo):
                    for sentencia in MIGRACIONES[i]: con.execute(sentencia)
                    con.execute(f"PRAGMA user_version = {i + 1}")
                con.execute("COMMIT")
            except BaseException:
                con.execute("ROLLBACK")
                raise
        finally:
            con.close()

    def _insertar_movimiento(self, con, m: dict) -> int:
        anterior_row = con.execute('SELECT huella FROM movimientos ORDER BY id DESC LIMIT 1').fetchone()
        firma = huella(anterior_row[0] if anterior_row else HUELLA_INICIAL, m)
        columnas = ','.join((*CAMPOS_HUELLA, 'huella'))
        marcas = ','.join('?' for _ in range(len(CAMPOS_HUELLA)+1))
        cur = con.execute(f'INSERT INTO movimientos({columnas}) VALUES({marcas})', tuple(m[c] for c in CAMPOS_HUELLA)+(firma,))
        return cur.lastrowid

    def verificar_libro(self) -> int | None:
        with self._lectura() as con:
            anterior = HUELLA_INICIAL
            for row in con.execute('SELECT * FROM movimientos ORDER BY id'):
                m = {c: row[c] for c in CAMPOS_HUELLA}
                esperada = huella(anterior, m)
                if row['huella'] != esperada: return row['id']
                anterior = row['huella']
            return None

    def _conectar(self):
        con = sqlite3.connect(self.ruta_bd, timeout=30, isolation_level=None)
        con.row_factory = sqlite3.Row
        con.execute('PRAGMA foreign_keys=ON')
        con.execute('PRAGMA recursive_triggers=ON')
        con.execute('PRAGMA busy_timeout=30000')
        return con

    @contextmanager
    def _transaccion(self):
        with self._lock:
            con = self._conectar()
            try:
                con.execute('BEGIN IMMEDIATE')
                yield con
                con.execute('COMMIT')
            except BaseException:
                con.execute('ROLLBACK')
                raise
            finally:
                con.close()

    @contextmanager
    def _lectura(self):
        with self._lock:
            con = self._conectar()
            try:
                con.execute('BEGIN')
                yield con
                con.execute('COMMIT')
            except BaseException:
                con.execute('ROLLBACK')
                raise
            finally:
                con.close()

    def comision(self, bruto_eur):
        return max(self.comision_min, centimos(bruto_eur * self.comision_pct))

    @staticmethod
    def normalizar_simbolo(simbolo):
        if not isinstance(simbolo, str):
            raise ErrorValidacion('Ticker no válido')
        s = simbolo.strip().upper()
        if not TICKER_OPERABLE.fullmatch(s):
            raise ErrorValidacion(f'Ticker no válido: «{s}»')
        return s

    @staticmethod
    def motivo_no_operable(simbolo, cot):
        if cot.tipo != 'EQUITY':
            return f'{simbolo} no es una acción ({cot.tipo}); solo se pueden comprar o vender acciones'
        if cot.divisa not in DIVISAS_OPERABLES:
            return f'Divisa no admitida: {cot.divisa}. En esta versión solo se opera en EUR y USD'
        return None

    def _validar(self, simbolo, lado, tipo, cantidad, limite, cot, cambio):
        s = self.normalizar_simbolo(simbolo)
        if lado not in ('compra','venta'): raise ErrorValidacion('Lado no válido: use «compra» o «venta»')
        if tipo not in ('mercado','limitada'): raise ErrorValidacion('Tipo no válido: use «mercado» o «limitada»')
        if isinstance(cantidad, bool) or not (isinstance(cantidad, int) or isinstance(cantidad, str) and RE_CANTIDAD.fullmatch(cantidad)):
            raise ErrorValidacion('La cantidad debe ser un número entero de acciones entre 1 y 1000000')
        q = int(cantidad)
        if not 1 <= q <= MAX_CANTIDAD: raise ErrorValidacion('La cantidad debe ser un número entero de acciones entre 1 y 1000000')
        if tipo == 'mercado' and limite is not None: raise ErrorValidacion('Una orden de mercado no lleva precio límite')
        lim = None
        if tipo == 'limitada':
            if not isinstance(limite, str) or not RE_LIMITE.fullmatch(limite) or Decimal(limite) <= 0:
                raise ErrorValidacion('El precio límite debe ser un número positivo con hasta 4 decimales (ejemplo: 4.25)')
            lim = Decimal(limite)
        if cot is None: raise ErrorMercado(f'No hay cotización de {s}')
        motivo = self.motivo_no_operable(s, cot)
        if motivo: raise ErrorValidacion(motivo)
        self._validar_cambio(cambio)
        if cot.divisa == 'USD':
            if cambio is None: raise ErrorMercado('No hay tipo de cambio EUR/USD')
            cambio_ref, fecha_cambio = cambio.precio, cambio.fecha
        else: cambio_ref, fecha_cambio = Decimal(1), None
        bruto = centimos(Decimal(q) * cot.precio / cambio_ref)
        com = self.comision(bruto)
        if lado == 'compra':
            importe = bruto + com
            factor = Decimal(1) if tipo == 'limitada' and cot.divisa == 'EUR' else Decimal(1) + self.margen_reserva
            precio_base = lim if tipo == 'limitada' else cot.precio
            bruto_res = centimos(Decimal(q) * precio_base * factor / cambio_ref)
            reserva = bruto_res + self.comision(bruto_res)
        else:
            importe, reserva, factor = bruto - com, Decimal('0.00'), Decimal(1)
        return dict(simbolo=s, nombre=cot.nombre[:80], lado=lado, tipo=tipo, cantidad=q, limite=lim,
                    divisa=cot.divisa, precio_ref=cot.precio, cambio_ref=cambio_ref, bruto_actual=bruto,
                    com_actual=com, importe_estimado=importe, reserva=reserva, factor=factor)

    @staticmethod
    def _validar_cambio(cambio):
        if cambio is not None and (cambio.simbolo != 'EURUSD=X' or cambio.divisa != 'USD'):
            raise ValueError('El tipo de cambio no es EUR/USD')

    def _motivo_espera(self, o, cot, cambio, ahora):
        if cot is None: return 'Esperando: cotización no disponible'
        if not cot.abierto: return 'Esperando: mercado cerrado'
        e = edad_segundos(cot, ahora)
        if e < -60: return 'Esperando: la hora de la cotización es posterior a la actual'
        if e > 1200: return f'Esperando: la última cotización tiene {minutos_arriba(e)} minutos (máximo 20)'
        if o['divisa'] == 'USD':
            if cambio is None: return 'Esperando: tipo de cambio EUR/USD no disponible'
            ec = edad_segundos(cambio, ahora)
            if ec < -60: return 'Esperando: la hora del tipo de cambio es posterior a la actual'
            if ec > 1200: return f'Esperando: el tipo de cambio tiene {minutos_arriba(ec)} minutos (máximo 20)'
        lim = o['limite']
        if o['tipo'] == 'limitada' and o['lado'] == 'compra' and cot.precio > lim:
            return f'Esperando: precio {texto_numero(cot.precio)} {cot.divisa} por encima del límite {texto_numero(lim)} {cot.divisa}'
        if o['tipo'] == 'limitada' and o['lado'] == 'venta' and cot.precio < lim:
            return f'Esperando: precio {texto_numero(cot.precio)} {cot.divisa} por debajo del límite {texto_numero(lim)} {cot.divisa}'
        return None

    def _efectivo(self, con):
        total = Decimal('0.00')
        for r in con.execute('SELECT importe_eur FROM movimientos'):
            total += Decimal(r[0])
        return total
    def _reservado(self, con, excluir_id=None):
        sql="SELECT reserva_eur FROM ordenes WHERE estado='pendiente' AND lado='compra'"
        args=()
        if excluir_id is not None: sql+=' AND id<>?'; args=(excluir_id,)
        total = Decimal('0.00')
        for r in con.execute(sql,args):
            total += Decimal(r[0])
        return total
    def _acciones_reservadas(self, con):
        out={}
        for r in con.execute("SELECT simbolo,cantidad FROM ordenes WHERE estado='pendiente' AND lado='venta'"):
            out[r['simbolo']]=out.get(r['simbolo'],0)+int(r['cantidad'])
        return out
    def _cartera(self, con):
        pos={}; realizado_total=Decimal('0.00')
        for m in con.execute("SELECT * FROM movimientos WHERE tipo<>'deposito' ORDER BY id"):
            p=pos.setdefault(m['simbolo'],dict(cantidad=0,coste=Decimal('0.00'),realizado=Decimal('0.00'),divisa=m['divisa'],nombre=m['nombre']))
            q=int(m['cantidad']); bruto=Decimal(m['bruto_eur']); com=Decimal(m['comision_eur'])
            if m['tipo']=='compra':
                p['cantidad']+=q; p['coste']+=bruto+com; p['divisa']=m['divisa']; p['nombre']=m['nombre']
            else:
                cv=centimos(p['coste']*q/p['cantidad']); r=(bruto-com)-cv
                p['realizado']+=r; realizado_total+=r; p['coste']-=cv; p['cantidad']-=q
        return pos,realizado_total

    def efectivo(self):
        with self._lectura() as c: return self._efectivo(c)
    def reservado(self):
        with self._lectura() as c: return self._reservado(c)
    def acciones_reservadas(self):
        with self._lectura() as c: return self._acciones_reservadas(c)
    def capital_inicial(self):
        with self._lectura() as c: return Decimal(c.execute("SELECT bruto_eur FROM movimientos WHERE tipo='deposito'").fetchone()[0])

    def previsualizar(self, simbolo, lado, tipo, cantidad, limite, cot, cambio):
        b=self._validar(simbolo,lado,tipo,cantidad,limite,cot,cambio)
        with self._lectura() as c:
            disponible=self._efectivo(c)-self._reservado(c)
            libres=None
            if lado=='venta':
                pos,_=self._cartera(c); p=pos.get(b['simbolo'],{}).get('cantidad',0)
                libres=p-self._acciones_reservadas(c).get(b['simbolo'],0)
                if b['cantidad']>libres: raise ErrorValidacion(f"No tienes suficientes acciones de {b['simbolo']}: disponibles {libres}, pedidas {b['cantidad']}")
            elif b['reserva']>disponible:
                raise ErrorValidacion(f"Efectivo insuficiente: hace falta reservar {texto_eur(b['reserva'])} y hay {texto_eur(disponible)} libres")
            espera=self._motivo_espera(b,cot,cambio,self.reloj())
            avisos=[AVISO_PRECIO]
            if b['divisa']=='USD': avisos.append(AVISO_CAMBIO.format(cambio=texto_numero(b['cambio_ref'],4)))
            if lado=='compra' and b['factor']!=1: avisos.append(AVISO_MARGEN.format(pct=texto_numero((self.margen_reserva*100).normalize(),0)))
            return dict(simbolo=b['simbolo'],nombre=b['nombre'],lado=lado,tipo=tipo,cantidad=b['cantidad'],limite=b['limite'],
                precio_ref=b['precio_ref'],divisa=b['divisa'],cambio_ref=b['cambio_ref'],bruto_actual_eur=b['bruto_actual'],
                comision_eur=b['com_actual'],importe_estimado_eur=b['importe_estimado'],reserva_eur=b['reserva'],
                disponible_antes_eur=disponible,disponible_despues_eur=disponible-b['reserva'],acciones_libres=libres,
                ejecutable_ahora=espera is None,motivo_espera=espera,avisos=avisos)

    def crear_orden(self, simbolo,lado,tipo,cantidad,limite,cot,cambio):
        b=self._validar(simbolo,lado,tipo,cantidad,limite,cot,cambio)
        with self._transaccion() as c:
            if lado=='venta':
                pos,_=self._cartera(c); libres=pos.get(b['simbolo'],{}).get('cantidad',0)-self._acciones_reservadas(c).get(b['simbolo'],0)
                if b['cantidad']>libres: raise ErrorValidacion(f"No tienes suficientes acciones de {b['simbolo']}: disponibles {libres}, pedidas {b['cantidad']}")
            else:
                libre=self._efectivo(c)-self._reservado(c)
                if b['reserva']>libre: raise ErrorValidacion(f"Efectivo insuficiente: hace falta reservar {texto_eur(b['reserva'])} y hay {texto_eur(libre)} libres")
            now=self.reloj()
            cur=c.execute("INSERT INTO ordenes(cuenta_id,simbolo,nombre,lado,tipo,cantidad,limite,divisa,precio_ref,cambio_ref,reserva_eur,estado,motivo,creada,actualizada,caduca) VALUES(1,?,?,?,?,?,?,?,?,?,?,'pendiente','Pendiente de evaluar',?,?,?)",
              (b['simbolo'],b['nombre'],lado,tipo,str(b['cantidad']),format(b['limite'],'f') if b['limite'] is not None else None,b['divisa'],format(b['precio_ref'],'f'),format(b['cambio_ref'],'f'),format(centimos(b['reserva']),'f'),iso(now),iso(now),iso(now+timedelta(days=self.caducidad_dias))))
            return cur.lastrowid

    def _cerrar(self,c,id,estado,motivo):
        cur=c.execute("UPDATE ordenes SET estado=?,motivo=?,actualizada=? WHERE id=? AND estado='pendiente'",(estado,motivo,iso(self.reloj()),id))
        if cur.rowcount!=1: raise RuntimeError('Transición de estado imposible')

    def evaluar_orden(self,orden_id,cot,cambio):
        with self._transaccion() as c:
            self._validar_cambio(cambio)
            row=c.execute('SELECT * FROM ordenes WHERE id=?',(orden_id,)).fetchone()
            if row is None: raise ErrorValidacion(f'La orden {orden_id} no existe')
            o=dict(row)
            if o['estado']!='pendiente': return o['estado']
            if cot is not None and cot.simbolo!=o['simbolo']: raise ValueError('La cotización no corresponde a la orden')
            ahora=self.reloj()
            if ahora>=desde_iso(o['caduca']): self._cerrar(c,orden_id,'caducada',f'Caducada: pasaron {self.caducidad_dias} días sin ejecutarse'); return 'caducada'
            if cot is not None and cot.divisa!=o['divisa']:
                self._cerrar(c,orden_id,'rechazada',f"Rechazada: la divisa de {o['simbolo']} cambió de {o['divisa']} a {cot.divisa}"); return 'rechazada'
            o['limite']=Decimal(o['limite']) if o['limite'] is not None else None
            m=self._motivo_espera(o,cot,cambio,ahora)
            if m:
                if m!=o['motivo']: c.execute('UPDATE ordenes SET motivo=?,actualizada=? WHERE id=?',(m,iso(ahora),orden_id))
                return 'pendiente'
            q=int(o['cantidad']); precio=cot.precio; cambio_x=cambio.precio if o['divisa']=='USD' else Decimal(1)
            bruto=centimos(Decimal(q)*precio/cambio_x); com=self.comision(bruto)
            delta=-(bruto+com) if o['lado']=='compra' else bruto-com
            efectivo=self._efectivo(c); otras=self._reservado(c,excluir_id=orden_id)
            pos,_=self._cartera(c)
            if o['lado']=='venta' and pos.get(o['simbolo'],{}).get('cantidad',0)<q:
                self._cerrar(c,orden_id,'rechazada','Rechazada: no hay acciones suficientes'); return 'rechazada'
            if efectivo+delta<otras:
                if o['lado']=='compra': motivo=f'Rechazada: el coste ({texto_eur(bruto+com)}) supera el efectivo libre ({texto_eur(efectivo-otras)})'
                else: motivo='Rechazada: la comisión dejaría el efectivo libre en negativo'
                self._cerrar(c,orden_id,'rechazada',motivo); return 'rechazada'
            self._insertar_movimiento(c, dict(cuenta_id=o['cuenta_id'],fecha=iso(ahora),tipo=o['lado'],orden_id=orden_id,
              simbolo=o['simbolo'],nombre=o['nombre'],cantidad=str(q),precio=format(precio,'f'),divisa=o['divisa'],cambio=format(cambio_x,'f'),
              bruto_eur=format(bruto,'f'),comision_eur=format(com,'f'),importe_eur=format(delta,'f'),fecha_cotizacion=iso(cot.fecha),
              fecha_cambio=iso(cambio.fecha) if o['divisa']=='USD' else None,fuente=cot.fuente))
            self._cerrar(c,orden_id,'ejecutada',MOTIVO_EJECUTADA); return 'ejecutada'

    def cancelar_orden(self,orden_id):
        with self._transaccion() as c:
            r=c.execute('SELECT estado FROM ordenes WHERE id=?',(orden_id,)).fetchone()
            if r is None: raise ErrorValidacion(f'La orden {orden_id} no existe')
            if r['estado']!='pendiente': raise ErrorValidacion(f"La orden {orden_id} no está pendiente (estado: {r['estado']})")
            self._cerrar(c,orden_id,'cancelada','Cancelada por el usuario')
        return self.orden(orden_id)

    def caducar_vencidas(self):
        with self._transaccion() as c:
            return c.execute("UPDATE ordenes SET estado='caducada',motivo=?,actualizada=? WHERE estado='pendiente' AND caduca<=?",(f'Caducada: pasaron {self.caducidad_dias} días sin ejecutarse',iso(self.reloj()),iso(self.reloj()))).rowcount

    @staticmethod
    def _fila(r):
        d=dict(r)
        for k in ('id','orden_id'):
            if d.get(k) is not None: d[k]=int(d[k])
        if 'cantidad' in d: d['cantidad']=int(d['cantidad'])
        return d
    def orden(self,id):
        with self._lectura() as c:
            r=c.execute('SELECT * FROM ordenes WHERE id=?',(id,)).fetchone()
            if r is None: raise ErrorValidacion(f'La orden {id} no existe')
            return self._fila(r)
    def ordenes(self,limite=200):
        with self._lectura() as c: return [self._fila(r) for r in c.execute('SELECT * FROM ordenes ORDER BY id DESC LIMIT ?',(limite,))]
    def ordenes_pendientes(self):
        with self._lectura() as c: return [self._fila(r) for r in c.execute("SELECT * FROM ordenes WHERE estado='pendiente' ORDER BY id ASC")]
    def movimientos(self,limite=500):
        with self._lectura() as c: return [self._fila(r) for r in c.execute('SELECT * FROM movimientos ORDER BY id DESC LIMIT ?',(limite,))]

    def valorar(self,precios):
        with self._lectura() as c:
            efectivo=self._efectivo(c); reservado=self._reservado(c); pos,realizado=self._cartera(c); reservas=self._acciones_reservadas(c)
            falta=[]; posiciones=[]; invertido=Decimal('0.00'); coste_total=Decimal('0.00')
            for s,p in sorted(pos.items()):
                if p['cantidad']<=0: continue
                coste=p['coste']; coste_total+=coste; pair=precios.get(s)
                precio=pair[0] if pair is not None else None; cambio=pair[1] if pair is not None else None
                valor=centimos(Decimal(p['cantidad'])*precio/cambio) if pair is not None else None
                if valor is None: falta.append(s)
                else: invertido+=valor
                posiciones.append(dict(simbolo=s,nombre=p['nombre'],divisa=p['divisa'],cantidad=p['cantidad'],reservadas=reservas.get(s,0),coste_eur=coste,precio_medio_eur=(coste/Decimal(p['cantidad'])).quantize(Decimal('0.0001'),rounding=ROUND_HALF_UP),realizado_eur=p['realizado'],precio=precio,cambio=cambio,valor_eur=valor,no_realizado_eur=valor-coste if valor is not None else None))
            inv=None if falta else invertido; patrimonio=None if inv is None else efectivo+inv
            return dict(capital_inicial=self.capital_inicial(),efectivo=efectivo,reservado=reservado,disponible=efectivo-reservado,invertido=inv,patrimonio=patrimonio,realizado=realizado,no_realizado=None if inv is None else inv-coste_total,resultado=None if patrimonio is None else patrimonio-self.capital_inicial(),faltan=falta,posiciones=posiciones)

    def guardar_foto(self,v):
        if v['patrimonio'] is None: return False
        with self._transaccion() as c:
            ahora=self.reloj(); ultima=c.execute('SELECT fecha FROM fotos_intradia ORDER BY id DESC LIMIT 1').fetchone()
            if ultima is None or desde_iso(ultima[0])<=ahora-timedelta(minutes=MINUTOS_ENTRE_FOTOS):
                c.execute('INSERT INTO fotos_intradia(cuenta_id,fecha,patrimonio,efectivo,invertido) VALUES(1,?,?,?,?)',(iso(ahora),format(centimos(v['patrimonio']),'f'),format(centimos(v['efectivo']),'f'),format(centimos(v['invertido']),'f')))
            c.execute("INSERT INTO fotos_diarias(cuenta_id,dia,fecha,patrimonio,efectivo,invertido) VALUES(1,?,?,?,?,?) ON CONFLICT(cuenta_id,dia) DO UPDATE SET fecha=excluded.fecha,patrimonio=excluded.patrimonio,efectivo=excluded.efectivo,invertido=excluded.invertido",(ahora.date().isoformat(),iso(ahora),format(centimos(v['patrimonio']),'f'),format(centimos(v['efectivo']),'f'),format(centimos(v['invertido']),'f')))
            return True
    def fotos_diarias(self):
        with self._lectura() as c: return [(r['dia'],Decimal(r['patrimonio'])) for r in c.execute('SELECT dia,patrimonio FROM fotos_diarias ORDER BY dia')]
