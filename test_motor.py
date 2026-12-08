import os
import sqlite3
import tempfile
import threading
from unittest import mock
import unittest
from datetime import datetime, timezone, timedelta
from decimal import Decimal as D

from comun import Cotizacion, ErrorValidacion, ErrorMercado
import motor
from motor import Motor

T0=datetime(2026,12,8,15,0,0,tzinfo=timezone.utc)
def cot(s,p,divisa='EUR',seg=60,abierto=True,tipo='EQUITY'):
    return Cotizacion(s,'Nombre '+s,D(p),divisa,tipo,T0-timedelta(seconds=seg),abierto)
def fx(p,seg=60): return cot('EURUSD=X',p,'USD',seg,True,'CURRENCY')

class TestMotor(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup); self.r=[T0]
        self.m=Motor(os.path.join(self.tmp.name,'x.db'),reloj=lambda:self.r[0])
    def buy(self,q=10,p='4.50',s='SAN.MC',div='EUR',change=None,lim=None,typ='mercado'):
        c=cot(s,p,div)
        i=self.m.crear_orden(s,'compra',typ,q,lim,c,change)
        return i,self.m.evaluar_orden(i,c,change)
    def test_M01(self):
        v=self.m.previsualizar('SAN.MC','compra','mercado',10,None,cot('SAN.MC','4.50'),None)
        self.assertEqual((v['reserva_eur'],v['importe_estimado_eur'],v['disponible_despues_eur']),(D('48.25'),D('46.00'),D('99951.75')))
        i,e=self.buy(); self.assertEqual(e,'ejecutada'); self.assertEqual(self.m.efectivo(),D('99954.00'))
        p=self.m.valorar({})['posiciones'][0]; self.assertEqual((p['cantidad'],p['coste_eur'],p['precio_medio_eur']),(10,D('46.00'),D('4.6000'))); self.assertEqual(self.m.reservado(),D('0.00'))
    def test_M02_M05_M06_M27(self):
        self.buy(); c=cot('SAN.MC','5.00'); i=self.m.crear_orden('SAN.MC','venta','mercado',4,None,c,None); self.assertEqual(self.m.evaluar_orden(i,c,None),'ejecutada')
        v=self.m.valorar({'SAN.MC':(D('5.00'),D(1))}); self.assertEqual((self.m.efectivo(),v['realizado'],v['posiciones'][0]['cantidad'],v['posiciones'][0]['coste_eur'],v['invertido'],v['no_realizado'],v['patrimonio'],v['resultado']),(D('99973.00'),D('.60'),6,D('27.60'),D('30.00'),D('2.40'),D('100003.00'),D('3.00')))
        # M5 se comprueba en una cartera limpia; esta instancia ya incluye la venta M2.
        m5=Motor(os.path.join(self.tmp.name,'m5.db'),reloj=lambda:self.r[0]); c=cot('SAN.MC','4.50')
        i=m5.crear_orden('SAN.MC','compra','mercado',10,None,c,None); m5.evaluar_orden(i,c,None)
        c=cot('SAN.MC','5.10'); i=m5.crear_orden('SAN.MC','compra','mercado',10,None,c,None); m5.evaluar_orden(i,c,None)
        v5=m5.valorar({}); self.assertEqual((v5['posiciones'][0]['coste_eur'],v5['posiciones'][0]['cantidad'],v5['posiciones'][0]['precio_medio_eur'],v5['efectivo']),(D('98.00'),20,D('4.9000'),D('99902.00')))
        # M6 and M27 use M5's clean portfolio, then add a sale and USD holding.
        c=cot('SAN.MC','6.00'); i=m5.crear_orden('SAN.MC','venta','mercado',5,None,c,None); m5.evaluar_orden(i,c,None)
        self.assertEqual((m5.valorar({})['realizado'],m5.valorar({})['posiciones'][0]['cantidad'],m5.valorar({})['posiciones'][0]['coste_eur'],m5.efectivo()),(D('4.50'),15,D('73.50'),D('99931.00')))
        c=cot('AAPL','200','USD'); x=fx('1.25'); i=m5.crear_orden('AAPL','compra','mercado',3,None,c,x); m5.evaluar_orden(i,c,x)
        v27=m5.valorar({'SAN.MC':(D('5.50'),D(1)),'AAPL':(D('210.00'),D('1.25'))})
        self.assertEqual((v27['efectivo'],v27['invertido'],v27['patrimonio'],v27['realizado'],v27['no_realizado']),(D('99450.00'),D('586.50'),D('100036.50'),D('4.50'),D('32.00')))
        self.assertEqual(v27['patrimonio'],m5.capital_inicial()+v27['realizado']+v27['no_realizado'])
        self.assertEqual(v27['efectivo'],sum((D(x['importe_eur']) for x in m5.movimientos()),D('0.00')))
        self.assertEqual(Motor(os.path.join(self.tmp.name,'m5.db'),reloj=lambda:self.r[0]).valorar({'SAN.MC':(D('5.50'),D(1)),'AAPL':(D('210.00'),D('1.25'))}),v27)
    def test_M03_M04(self):
        with self.assertRaisesRegex(ErrorValidacion,'Efectivo insuficiente: hace falta reservar 141.751,00 EUR y hay 100.000,00 EUR libres'): self.m.crear_orden('SAN.MC','compra','mercado',30000,None,cot('SAN.MC','4.50'),None)
        self.buy()
        with self.assertRaisesRegex(ErrorValidacion,'disponibles 10, pedidas 11'): self.m.crear_orden('SAN.MC','venta','mercado',11,None,cot('SAN.MC','5'),None)
        c=cot('SAN.MC','5',abierto=False); i=self.m.crear_orden('SAN.MC','venta','mercado',6,None,c,None); self.m.evaluar_orden(i,c,None)
        with self.assertRaisesRegex(ErrorValidacion,'disponibles 4, pedidas 5'): self.m.crear_orden('SAN.MC','venta','mercado',5,None,c,None)
    def test_M07_M08(self):
        m=Motor(os.path.join(self.tmp.name,'fee.db'),comision_pct='.002',reloj=lambda:self.r[0]); c=cot('SAN.MC','4.50')
        ids=[]
        for q in (100,1000):
            i=m.crear_orden('SAN.MC','compra','mercado',q,None,c,None); ids.append(i); m.evaluar_orden(i,c,None)
        self.assertEqual([x['comision_eur'] for x in reversed(m.movimientos()) if x['tipo']=='compra'],['1.00','9.00'])
        m2=Motor(os.path.join(self.tmp.name,'half.db'),comision_pct='.0025',reloj=lambda:self.r[0]); i=m2.crear_orden('SAN.MC','compra','mercado',1,None,cot('SAN.MC','1002'),None); m2.evaluar_orden(i,cot('SAN.MC','1002'),None); self.assertEqual(m2.movimientos()[0]['comision_eur'],'2.51')
    def test_M09_M10_M11_M12(self):
        i,e=self.buy(3,'200','AAPL','USD',fx('1.25')); self.assertEqual(e,'ejecutada'); x=self.m.movimientos()[0]; self.assertEqual((x['bruto_eur'],x['importe_eur'],x['precio'],x['divisa'],x['cambio']),('480.00','-481.00','200','USD','1.25'))
        m=Motor(os.path.join(self.tmp.name,'usd.db'),reloj=lambda:self.r[0]); i=m.crear_orden('AAPL','compra','mercado',7,None,cot('AAPL','123.45','USD'),fx('1.0843')); m.evaluar_orden(i,cot('AAPL','123.45','USD'),fx('1.0843')); self.assertEqual(m.movimientos()[0]['bruto_eur'],'796.97')
        with self.assertRaisesRegex(ErrorValidacion,'Divisa no admitida: GBP'): self.m.crear_orden('VOD.L','compra','mercado',1,None,cot('VOD.L','.725','GBP'),None)
        with self.assertRaisesRegex(ErrorValidacion,'Ticker no válido: «\^IBEX»'): self.m.crear_orden('^IBEX','compra','mercado',1,None,None,None)
        with self.assertRaisesRegex(ErrorValidacion,'SPX no es una acción'): self.m.crear_orden('SPX','compra','mercado',1,None,cot('SPX','5000',tipo='INDEX'),None)
    def test_M13_M14_M15_M16_M17(self):
        i,e=self.buy(10,'4.50',lim='4.60',typ='limitada'); self.assertEqual((e,self.m.movimientos()[0]['importe_eur']),('ejecutada','-46.00'))
        i=self.m.crear_orden('SAN.MC','compra','limitada',10,'4.40',cot('SAN.MC','4.50'),None); self.assertEqual(self.m.evaluar_orden(i,cot('SAN.MC','4.50'),None),'pendiente'); self.assertEqual(self.m.orden(i)['motivo'],'Esperando: precio 4,50 EUR por encima del límite 4,40 EUR'); self.assertEqual(self.m.reservado(),D('45.00'))
        self.m.cancelar_orden(i)
        with self.assertRaisesRegex(ErrorValidacion,'estado: cancelada'): self.m.cancelar_orden(i)
        with self.assertRaisesRegex(ErrorValidacion,'orden 99 no existe'): self.m.cancelar_orden(99)
        self.assertEqual(self.m.orden(i)['motivo'],'Cancelada por el usuario')
        j=self.m.crear_orden('AAPL','compra','limitada',2,'190.00',cot('AAPL','200','USD'),fx('1.25')); self.assertEqual(self.m.orden(j)['reserva_eur'],'320.20')
        self.assertEqual(self.m.evaluar_orden(j,cot('AAPL','189','USD'),fx('1.20')),'ejecutada'); self.assertEqual(self.m.movimientos()[0]['importe_eur'],'-316.00')
    def test_M18_M19_M20(self):
        i,e=self.buy(); self.assertEqual(self.m.evaluar_orden(i,cot('SAN.MC','4.50'),None),'ejecutada'); self.assertEqual(sum(x['tipo']=='compra' for x in self.m.movimientos()),1)
        with self.assertRaises(sqlite3.DatabaseError):
            with self.m._transaccion() as c: c.execute("INSERT INTO movimientos(fecha,tipo,orden_id,cantidad,bruto_eur,comision_eur,importe_eur) VALUES('x','compra',?,'1','1','0','-1')",(i,))
        m=Motor(os.path.join(self.tmp.name,'thread.db'),capital_inicial='1000.00',reloj=lambda:self.r[0]); barrier=threading.Barrier(8); out=[]
        def create():
            barrier.wait()
            try: m.crear_orden('SAN.MC','compra','mercado',150,None,cot('SAN.MC','4.50',abierto=False),None); out.append('ok')
            except ErrorValidacion as e: out.append(str(e))
        ts=[threading.Thread(target=create) for _ in range(8)]; [t.start() for t in ts]; [t.join() for t in ts]
        self.assertEqual(out.count('ok'),1); self.assertEqual(out.count('Efectivo insuficiente: hace falta reservar 709,75 EUR y hay 290,25 EUR libres'),7); self.assertEqual(m.reservado(),D('709.75'))
    def test_M20_repetido_M21_M22_M23(self):
        i=self.m.crear_orden('SAN.MC','compra','mercado',1,None,cot('SAN.MC','4.5',abierto=False),None); self.assertEqual(self.m.evaluar_orden(i,cot('SAN.MC','4.5',abierto=False),None),'pendiente'); self.assertEqual(self.m.orden(i)['motivo'],'Esperando: mercado cerrado')
        results=[]; ts=[threading.Thread(target=lambda:results.append(self.m.evaluar_orden(i,cot('SAN.MC','4.5'),None))) for _ in range(8)]; [t.start() for t in ts]; [t.join() for t in ts]; self.assertEqual(results,['ejecutada']*8); self.assertEqual(sum(x['tipo']=='compra' for x in self.m.movimientos()),1)
        for seg,msg in [(1260,'21 minutos'),(-120,'posterior')]:
            j=self.m.crear_orden('SAN.MC','compra','mercado',1,None,cot('SAN.MC','4.5',seg=60,abierto=False),None); self.m.evaluar_orden(j,cot('SAN.MC','4.5',seg=seg),None); self.assertIn(msg,self.m.orden(j)['motivo'])
        self.assertEqual(self.m.evaluar_orden(j,cot('SAN.MC','4.5',seg=1200),None),'ejecutada')
        u=self.m.crear_orden('AAPL','compra','mercado',1,None,cot('AAPL','200','USD'),fx('1.25')); self.m.evaluar_orden(u,cot('AAPL','200','USD'),fx('1.25',1500)); self.assertIn('25 minutos',self.m.orden(u)['motivo'])
    def test_M24_M25(self):
        m=Motor(os.path.join(self.tmp.name,'r.db'),capital_inicial='1000.00',reloj=lambda:self.r[0]); a=m.crear_orden('SAN.MC','compra','limitada',100,'4.00',cot('SAN.MC','4.5',abierto=False),None); m.evaluar_orden(a,cot('SAN.MC','4.5',abierto=False),None)
        b=m.crear_orden('SAN.MC','compra','mercado',120,None,cot('SAN.MC','4.5',abierto=False),None); self.assertEqual(m.orden(a)['reserva_eur'],'401.00'); self.assertEqual(m.orden(b)['reserva_eur'],'568.00')
        self.assertEqual(m.evaluar_orden(b,cot('SAN.MC','5'),None),'rechazada'); self.assertIn('601,00 EUR',m.orden(b)['motivo']); self.assertEqual(m.efectivo(),D('1000.00'))
        m2=Motor(os.path.join(self.tmp.name,'r2.db'),capital_inicial='1000.00',reloj=lambda:self.r[0]); a=m2.crear_orden('SAN.MC','compra','limitada',100,'4.00',cot('SAN.MC','4.5',abierto=False),None); m2.evaluar_orden(a,cot('SAN.MC','4.5',abierto=False),None); b=m2.crear_orden('SAN.MC','compra','mercado',120,None,cot('SAN.MC','4.5',abierto=False),None); self.assertEqual(m2.evaluar_orden(b,cot('SAN.MC','4.9'),None),'ejecutada'); self.assertEqual(m2.efectivo(),D('411.00')); self.assertEqual(m2.reservado(),D('401.00'))
    def test_M26_M28_M29_M30(self):
        i=self.m.crear_orden('SAN.MC','compra','mercado',1,None,cot('SAN.MC','4.5',abierto=False),None); self.r[0]=T0+timedelta(days=30)-timedelta(seconds=1); self.assertEqual(self.m.caducar_vencidas(),0); self.r[0]=T0+timedelta(days=30); self.assertEqual(self.m.caducar_vencidas(),1); self.assertEqual(self.m.orden(i)['estado'],'caducada'); self.assertEqual(self.m.orden(i)['motivo'],'Caducada: pasaron 30 días sin ejecutarse'); self.assertEqual(self.m.reservado(),D('0.00'))
        for sql in ('UPDATE movimientos SET importe_eur="1"','DELETE FROM movimientos','DELETE FROM ordenes',f"UPDATE ordenes SET estado='pendiente' WHERE id={i}"):
            with self.assertRaises(sqlite3.DatabaseError):
                with self.m._transaccion() as c: c.execute(sql)
        cases=[('compra','mercado','0',None,'La cantidad debe ser'),('compra','mercado','1.5',None,'La cantidad debe ser'),('compra','mercado',1.5,None,'La cantidad debe ser'),('compra','limitada',1,'abc','El precio límite debe'),('compra','limitada',1,'4.12345','El precio límite debe'),('buy','mercado',1,None,'Lado no válido'),('compra','mercado',1,'4','Una orden de mercado')]
        for side,typ,q,lim,msg in cases:
            with self.assertRaisesRegex(ErrorValidacion,msg): self.m.crear_orden('SAN.MC',side,typ,q,lim,cot('SAN.MC','4.5'),None)
        self.r[0]=T0; self.buy(); v=self.m.valorar({}); self.assertIsNone(v['invertido']); self.assertIsNone(v['patrimonio']); self.assertIsNone(v['no_realizado']); self.assertIsNone(v['resultado']); self.assertEqual(v['faltan'],['SAN.MC'])
    def test_M31_fotos(self):
        for minute,pat in [(0,'100000'),(5,'100010'),(15,'100020'),(1440,'100030')]:
            self.r[0]=T0+timedelta(minutes=minute); self.assertTrue(self.m.guardar_foto(dict(patrimonio=D(pat),efectivo=D(pat),invertido=D('0.00'))))
        self.assertEqual(self.m.fotos_diarias(),[('2026-12-08',D('100020.00')),('2026-12-09',D('100030.00'))])
        with self.m._lectura() as c: self.assertEqual(c.execute('SELECT count(*) FROM fotos_intradia').fetchone()[0],3)
        self.assertFalse(self.m.guardar_foto(dict(patrimonio=None,efectivo=D(0),invertido=D(0))))

    def test_M32_a_M37_migraciones(self):
        ruta=os.path.join(self.tmp.name,'mig.db')
        m=Motor(ruta,reloj=lambda:T0)
        with m._lectura() as c:
            self.assertEqual(c.execute('PRAGMA user_version').fetchone()[0],1)
            self.assertEqual(tuple(c.execute('SELECT * FROM cuentas').fetchone()),(1,'Cuenta simulada','simulada','EUR','2026-12-08T15:00:00Z'))
        self.assertEqual(list(__import__('pathlib').Path(self.tmp.name).glob('*.bak')),[])
        Motor(ruta,reloj=lambda:T0)
        self.assertEqual(sum(x['tipo']=='deposito' for x in m.movimientos()),1)
        db=os.path.join(self.tmp.name,'future.db'); c=sqlite3.connect(db); c.execute('PRAGMA user_version=99'); c.close()
        with self.assertRaisesRegex(RuntimeError,'esquema 99; este programa llega al 1'): Motor(db)
        db=os.path.join(self.tmp.name,'old.db'); c=sqlite3.connect(db); c.execute('CREATE TABLE orders(x)'); c.close()
        with self.assertRaisesRegex(RuntimeError,'La base de datos no es de este programa:'): Motor(db)
        db=os.path.join(self.tmp.name,'upgrade.db'); Motor(db,reloj=lambda:T0)
        extra=motor.MIGRACIONES + [['CREATE TABLE prueba(x)']]
        with mock.patch('motor.MIGRACIONES',extra): Motor(db,reloj=lambda:T0)
        bak=sqlite3.connect(db+'.v1.bak'); self.assertEqual(bak.execute('PRAGMA user_version').fetchone()[0],1); self.assertIsNone(bak.execute("SELECT name FROM sqlite_master WHERE name='prueba'").fetchone()); bak.close()
        c=sqlite3.connect(db); self.assertEqual(c.execute('PRAGMA user_version').fetchone()[0],2); c.close()
        db=os.path.join(self.tmp.name,'rollback.db'); Motor(db,reloj=lambda:T0)
        with self.assertRaises(sqlite3.OperationalError):
            with mock.patch('motor.MIGRACIONES',motor.MIGRACIONES + [['CREATE TABLE prueba(x)','ESTO NO ES SQL']]): Motor(db,reloj=lambda:T0)
        c=sqlite3.connect(db); self.assertEqual(c.execute('PRAGMA user_version').fetchone()[0],1); self.assertIsNone(c.execute("SELECT name FROM sqlite_master WHERE name='prueba'").fetchone()); c.close()

    def test_M38_a_M43_libro(self):
        with self.assertRaises(sqlite3.DatabaseError):
            with self.m._transaccion() as c: c.execute("INSERT INTO movimientos(fecha,tipo,cantidad,bruto_eur,comision_eur,importe_eur,huella) VALUES('x','dividendo','0','0','0','0','bad')")
        self.buy()
        with self.assertRaisesRegex(sqlite3.DatabaseError,'Movimiento incoherente con su orden'):
            with self.m._transaccion() as c: c.execute("INSERT INTO movimientos(fecha,tipo,cantidad,bruto_eur,comision_eur,importe_eur,huella) VALUES('x','compra','1','1','0','-1','a')")
        with self.assertRaisesRegex(sqlite3.DatabaseError,'Movimiento incoherente con su orden'):
            with self.m._transaccion() as c: c.execute("INSERT INTO movimientos(fecha,tipo,orden_id,cantidad,bruto_eur,comision_eur,importe_eur,huella) VALUES('x','compra',1,'9','1','0','-1','b')")
        with self.assertRaisesRegex(sqlite3.DatabaseError,'Movimiento incoherente con su orden'):
            with self.m._transaccion() as c: c.execute("INSERT INTO movimientos(fecha,tipo,orden_id,cantidad,bruto_eur,comision_eur,importe_eur,huella) VALUES('x','deposito',1,'0','1','0','1','c')")
        with self.assertRaises(sqlite3.DatabaseError):
            with self.m._transaccion() as c: c.execute("INSERT INTO movimientos(cuenta_id,fecha,tipo,cantidad,bruto_eur,comision_eur,importe_eur,huella) VALUES(1,'x','deposito','0','1','0','1','dup')")
        m=Motor(os.path.join(self.tmp.name,'firma.db'),reloj=lambda:T0)
        self.assertEqual(m.movimientos()[0]['huella'],'a681976ffd05f6cf379159aaaf0f626135052eb000c7ada0aeec3df2c6178368')
        self.assertEqual(m.verificar_libro(),None)
        with self.assertRaisesRegex(sqlite3.DatabaseError, 'El libro de movimientos es inmutable'):
            with m._transaccion() as c:
                c.execute("INSERT OR REPLACE INTO movimientos(id,cuenta_id,fecha,tipo,cantidad,bruto_eur,comision_eur,importe_eur,huella) VALUES(1,1,'x','deposito','0','1','0','1','replacement')")
        i=m.crear_orden('SAN.MC','compra','mercado',10,None,cot('SAN.MC','4.50',seg=60),None); self.assertEqual(m.evaluar_orden(i,cot('SAN.MC','4.50',seg=60),None),'ejecutada')
        self.assertEqual(m.movimientos()[0]['huella'],'520e91dd2d7ce592a1e69aa16a8252407ffe0b97531e428307d960c910052aae'); self.assertIsNone(m.verificar_libro())
        with m._transaccion() as c: c.execute('DROP TRIGGER mov_sin_update'); c.execute("UPDATE movimientos SET importe_eur='-6.00' WHERE id=2")
        self.assertEqual(m.verificar_libro(),2)

    def test_M44_sin_agregados_sql(self):
        import re
        texto = __import__('pathlib').Path(motor.__file__).read_text(encoding='utf-8')
        self.assertIsNone(re.search(r"\b(SUM|TOTAL|AVG)\s*\(", texto, re.I))

    def test_M45_cambio_simbolo_incorrecto(self):
        cambio = cot('EURUSD=X', '1.25', 'EUR', tipo='CURRENCY')
        with self.assertRaisesRegex(ValueError, 'El tipo de cambio no es EUR/USD'):
            self.m.crear_orden('AAPL', 'compra', 'mercado', 1, None, cot('AAPL', '200', 'USD'), cambio)

    def test_M46_cambio_divisa_incorrecta(self):
        cambio = cot('GBPUSD=X', '1.25', 'USD', tipo='CURRENCY')
        with self.assertRaisesRegex(ValueError, 'El tipo de cambio no es EUR/USD'):
            self.m.crear_orden('AAPL', 'compra', 'mercado', 1, None, cot('AAPL', '200', 'USD'), cambio)

if __name__=='__main__': unittest.main()
