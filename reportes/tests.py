from datetime import date, timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from compras.models import CartaBuscada, Cita, ItemCita
from compras.servicios import registrar_compra
from cuentas.models import Usuario
from inventario.models import Carta, Categoria, Expansion, MovimientoStock, Producto, StockCarta
from inventario.stock import registrar_movimiento
from torneos.servicios import crear_torneo, inscribir_en_tienda
from ventas.models import Venta
from ventas.servicios import anular_venta, crear_venta

from . import consultas

CLAVE = "clave-segura-123"
EFECTIVO = Venta.MedioPago.EFECTIVO
Tipo = MovimientoStock.Tipo


class DatosReportes(TestCase):
    def setUp(self):
        self.admin = Usuario.objects.create_user("admin1", password=CLAVE, rol=Usuario.Rol.ADMINISTRADOR)
        self.vendedor = Usuario.objects.create_user("vendedor1", password=CLAVE, rol=Usuario.Rol.VENDEDOR)
        self.cliente = Usuario.objects.create_user("cliente1", password=CLAVE)
        gd01 = Expansion.objects.create(codigo="GD01", nombre="Newtype Rising")
        self.sobre = Producto.objects.create(
            nombre="Sobre GD01", categoria=Categoria.objects.create(nombre="Sobres"), expansion=gd01, precio=4000
        )
        registrar_movimiento(self.sobre, Tipo.ENTRADA, 20, self.admin)
        carta = Carta.objects.create(
            codigo="GD01-001", nombre="Gundam", expansion=gd01, rareza=Carta.Rareza.RARA, tipo=Carta.Tipo.UNIDAD
        )
        self.nm = StockCarta.objects.create(carta=carta, estado="NM", precio=10000)
        self.lp = StockCarta.objects.create(carta=carta, estado="LP", precio=8000)
        registrar_movimiento(self.lp, Tipo.ENTRADA, 3, self.admin)  # sin costo conocido (ej. de sobres)
        self.hoy = timezone.localdate()

    def comprar_nm(self, cantidad, precio):
        buscada = CartaBuscada.objects.create(
            carta=self.nm.carta, cantidad=10, porcentaje=80,
            vigente_hasta=timezone.now() + timedelta(days=5), creada_por=self.admin,
        )
        cita = Cita.objects.create(cliente=self.cliente, fecha_hora=timezone.now() + timedelta(hours=Cita.objects.count() + 1))
        item = ItemCita.objects.create(cita=cita, carta_buscada=buscada, cantidad=cantidad)
        return registrar_compra(cita, [(item, cantidad, "NM", precio, None)], "TRANSFERENCIA", self.admin)

    def vender(self, lineas, medio=EFECTIVO, descuento=0):
        return crear_venta(lineas, self.vendedor, canal=Venta.Canal.POS, medio_pago=medio, descuento=descuento)


class ConsultasTests(DatosReportes):
    def test_resumen_ventas_solo_pagadas(self):
        self.vender([(self.sobre, 2)])
        self.vender([(self.sobre, 1)], medio=Venta.MedioPago.DEBITO, descuento=1000)
        anulada = self.vender([(self.sobre, 5)])
        anular_venta(anulada, self.admin, "error")

        resumen = consultas.resumen_ventas(self.hoy, self.hoy)
        self.assertEqual((resumen["cantidad"], resumen["total"], resumen["descuentos"]), (2, 11000, 1000))
        self.assertEqual(resumen["ticket_promedio"], 5500)
        self.assertEqual({f["medio_pago"]: f["total"] for f in resumen["por_medio"]}, {"EFECTIVO": 8000, "DEBITO": 3000})
        self.assertEqual(consultas.ventas_por_dia(self.hoy, self.hoy)[0]["total"], 11000)
        # Fuera del periodo no cuenta
        ayer = self.hoy - timedelta(days=1)
        self.assertEqual(consultas.resumen_ventas(ayer, ayer)["cantidad"], 0)

    def test_mas_vendidos_sin_inscripciones(self):
        torneo = crear_torneo(
            {"nombre": "Semanal", "fecha_hora": timezone.now() + timedelta(days=2), "cupos": 8}, precio=5000, usuario=self.admin
        )
        for _ in range(3):
            inscribir_en_tienda(torneo, self.vendedor, EFECTIVO, nombre_jugador="Jugador")
        self.vender([(self.sobre, 2), (self.lp, 1)])
        filas = consultas.mas_vendidos(self.hoy, self.hoy)
        self.assertEqual([f["unidades"] for f in filas], [2, 1])
        self.assertNotIn("Inscripción", " ".join(f["descripcion"] for f in filas))

    def test_ganancia_con_costo_promedio(self):
        self.comprar_nm(1, 6000)
        self.comprar_nm(1, 8000)  # costo promedio 7.000
        self.vender([(self.nm, 2), (self.lp, 1)])
        ganancia = consultas.ganancia_cartas(self.hoy, self.hoy)
        self.assertEqual((ganancia["ingreso"], ganancia["costo"], ganancia["ganancia"]), (20000, 14000, 6000))
        self.assertEqual(ganancia["margen"], 30)
        self.assertEqual((ganancia["unidades_sin_costo"], ganancia["ingreso_sin_costo"]), (1, 8000))
        self.assertEqual(consultas.resumen_compras(self.hoy, self.hoy)["total"], 14000)

    def test_reparto_70_30(self):
        self.vender([(self.sobre, 8)])
        anular_venta(self.vender([(self.sobre, 1)]), self.admin, "error")  # no cuenta como vendida
        registrar_movimiento(self.sobre, Tipo.APERTURA, 2, self.admin)
        fila = consultas.reparto_sellado()[0]
        self.assertEqual((fila.vendidas, fila.abiertas), (8, 2))
        self.assertEqual((fila.porcentaje_vendido, fila.porcentaje_abierto), (80, 20))


class VistaReportesTests(DatosReportes):
    def test_solo_administrador(self):
        url = reverse("reportes:panel")
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(self.vendedor)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(url), "Reportes")

    def test_periodo_y_fechas_invalidas(self):
        self.vender([(self.sobre, 1)])
        self.client.force_login(self.admin)
        respuesta = self.client.get(reverse("reportes:panel"), {"desde": self.hoy, "hasta": self.hoy})
        self.assertContains(respuesta, "$4.000")
        respuesta = self.client.get(reverse("reportes:panel"), {"desde": self.hoy, "hasta": date(2000, 1, 1)})
        self.assertContains(respuesta, "Se muestra el mes actual")
