from datetime import date, timedelta
from io import BytesIO

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from config.excel import TIPO_XLSX, Hoja, libro_excel
from compras.models import CartaBuscada, Cita, ItemCita
from compras.servicios import registrar_compra
from cuentas.models import Usuario
from inventario.models import Carta, Categoria, Expansion, MovimientoStock, Producto, Proveedor, StockCarta
from inventario.recepciones import registrar_recepcion
from inventario.stock import registrar_movimiento
from torneos.servicios import crear_torneo, inscribir_en_tienda
from ventas.models import Venta
from ventas.servicios import anular_venta, crear_venta

from . import consultas
from config.excel import FILA_ENCABEZADO, FORMATO_PESOS
from config.pruebas import abrir_caja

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
    def setUp(self):
        super().setUp()
        abrir_caja()  # sin caja abierta no se vende en el local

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

    def test_margen_bruto_con_costo_promedio(self):
        self.comprar_nm(1, 6000)
        self.comprar_nm(1, 8000)  # costo promedio 7.000
        self.vender([(self.nm, 2), (self.lp, 1)])
        margen = consultas.margen_bruto(self.hoy, self.hoy)["cartas"]
        # Ingresos 20.000 con IVA → 16.807 netos + 3.193 de IVA; el margen es sobre el neto
        self.assertEqual((margen["ingreso"], margen["neto"], margen["iva"]), (20000, 16807, 3193))
        self.assertEqual((margen["costo"], margen["margen"], margen["porcentaje"]), (14000, 2807, 17))
        self.assertEqual((margen["unidades_sin_costo"], margen["ingreso_sin_costo"]), (1, 8000))
        self.assertEqual(consultas.resumen_compras(self.hoy, self.hoy)["total"], 14000)

    def test_margen_del_sellado_con_recepcion(self):
        proveedor = Proveedor.objects.create(nombre="Distribuidora", rut="76.086.428-5")
        # 20 sobres sin costo + 10 a $2.500: el promedio parte en 2.500 (antes no había costo)
        registrar_recepcion(proveedor, "F-1", self.hoy, [(self.sobre, 10, 2500)], self.admin)
        self.vender([(self.sobre, 2)])
        sellado = consultas.margen_bruto(self.hoy, self.hoy)["sellado"]
        self.assertEqual((sellado["ingreso"], sellado["neto"], sellado["costo"], sellado["margen"]), (8000, 6723, 5000, 1723))
        total = consultas.margen_bruto(self.hoy, self.hoy)["total"]
        self.assertEqual(total["margen"], 1723)
        egresos = consultas.egresos(self.hoy, self.hoy)
        self.assertEqual((egresos["proveedores"], egresos["cantidad_recepciones"], egresos["total"]), (25000, 1, 25000))
        valor = consultas.valorizacion_inventario()["sellado"]
        self.assertEqual((valor["unidades"], valor["a_costo"], valor["a_precio"]), (28, 28 * 2500, 28 * 4000))

    def test_el_margen_usa_el_costo_del_momento_de_la_venta(self):
        self.comprar_nm(1, 6000)
        self.vender([(self.nm, 1)])
        self.comprar_nm(1, 8000)  # el nuevo costo no cambia la venta anterior
        self.assertEqual(consultas.margen_bruto(self.hoy, self.hoy)["cartas"]["costo"], 6000)

    def test_mermas_por_causa_y_sellado_abierto(self):
        proveedor = Proveedor.objects.create(nombre="Distribuidora", rut="76.086.428-5")
        sobre2 = Producto.objects.create(nombre="Sobre GD02", categoria=self.sobre.categoria, precio=4000)
        registrar_recepcion(proveedor, "F-2", self.hoy, [(sobre2, 10, 3000)], self.admin)
        registrar_movimiento(sobre2, Tipo.SALIDA, 2, self.admin, "Sobres rotos", causa=MovimientoStock.Causa.MERMA)
        registrar_movimiento(sobre2, Tipo.SALIDA, 1, self.admin, "Premio local", causa=MovimientoStock.Causa.USO_INTERNO)
        registrar_movimiento(sobre2, Tipo.APERTURA, 3, self.admin)
        salidas = consultas.salidas_de_stock(self.hoy, self.hoy)
        por_causa = {f["causa"]: (f["unidades"], f["costo"]) for f in salidas["por_causa"]}
        self.assertEqual(por_causa, {"MERMA": (2, 6000), "USO_INTERNO": (1, 3000)})
        self.assertEqual((salidas["unidades"], salidas["costo"]), (3, 9000))
        self.assertEqual((salidas["abierto_unidades"], salidas["abierto_costo"]), (3, 9000))

    def test_reparto_70_30(self):
        self.vender([(self.sobre, 8)])
        anular_venta(self.vender([(self.sobre, 1)]), self.admin, "error")  # no cuenta como vendida
        registrar_movimiento(self.sobre, Tipo.APERTURA, 2, self.admin)
        fila = consultas.reparto_sellado()[0]
        self.assertEqual((fila.vendidas, fila.abiertas), (8, 2))
        self.assertEqual((fila.porcentaje_vendido, fila.porcentaje_abierto), (80, 20))


class VistaReportesTests(DatosReportes):
    def setUp(self):
        super().setUp()
        abrir_caja()  # sin caja abierta no se vende en el local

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


# --- Exportar a Excel ---


class ExportarExcelTests(DatosReportes):
    def setUp(self):
        super().setUp()
        abrir_caja()  # sin caja abierta no se vende en el local

    def libro(self, respuesta):
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta["Content-Type"], TIPO_XLSX)
        self.assertIn("attachment;", respuesta["Content-Disposition"])
        return load_workbook(BytesIO(respuesta.content))

    def test_utilidad_guarda_formulas_como_texto_y_da_formato(self):
        libro = libro_excel([Hoja("Prueba", ["Nombre", "Fecha", "Monto"],
                                  [["=1+1", timezone.now(), 5000], ["@SUMA(A1)", None, 0]], pesos=["Monto"])])
        hoja = libro["Prueba"]
        primera = FILA_ENCABEZADO + 1  # arriba van el título, la fecha y el encabezado
        self.assertEqual(hoja[f"A{primera}"].data_type, "s")  # texto, no fórmula
        self.assertEqual(hoja[f"A{primera + 1}"].data_type, "s")
        self.assertEqual(hoja[f"C{primera}"].number_format, FORMATO_PESOS)
        self.assertIsNone(hoja[f"B{primera}"].value.tzinfo)
        self.assertEqual(hoja.freeze_panes, f"A{primera}")
        self.assertEqual(hoja["A1"].value, "Emperor TCG · Prueba")

    def test_solo_administrador(self):
        urls = [reverse("ventas:exportar_ventas"), reverse("inventario:exportar_cartas"),
                reverse("inventario:exportar_productos"), reverse("gestion:exportar_clientes"), reverse("reportes:exportar")]
        for url in urls:
            self.assertEqual(self.client.get(url).status_code, 302, url)
        self.client.force_login(self.vendedor)
        for url in urls:
            self.assertEqual(self.client.get(url).status_code, 403, url)
        self.client.force_login(self.admin)
        for url in urls:
            self.libro(self.client.get(url))

    def test_ventas_respetan_los_filtros_y_traen_el_detalle(self):
        self.vender([(self.sobre, 2)])
        self.vender([(self.lp, 1)], medio=Venta.MedioPago.DEBITO)
        self.client.force_login(self.admin)
        libro = self.libro(self.client.get(reverse("ventas:exportar_ventas"), {"medio_pago": "DEBITO", "desde": "mal"}))
        ventas = list(libro["Ventas"].iter_rows(min_row=FILA_ENCABEZADO + 1, values_only=True))
        self.assertEqual(len(ventas), 2)  # la venta y la fila TOTAL
        self.assertEqual((ventas[0][6], ventas[0][11]), ("Débito", 8000))
        self.assertEqual((ventas[1][0], ventas[1][11]), ("TOTAL", 8000))
        detalle = list(libro["Detalle"].iter_rows(min_row=FILA_ENCABEZADO + 1, values_only=True))
        self.assertEqual([(d[4], d[6]) for d in detalle], [(1, 8000), (1, 8000)])  # línea y TOTAL
        self.assertIn("Medio de pago: Débito", libro["Ventas"]["A2"].value)

    def test_inventario_y_clientes(self):
        self.client.force_login(self.admin)
        cartas = list(self.libro(self.client.get(reverse("inventario:exportar_cartas")))["Cartas"].iter_rows(min_row=FILA_ENCABEZADO + 1, values_only=True))
        cartas = [c for c in cartas if c[0] != "TOTAL"]
        self.assertEqual({(c[0], c[7], c[9]) for c in cartas}, {("GD01-001", "Near Mint (NM)", 0), ("GD01-001", "Lightly Played (LP)", 3)})
        productos = list(self.libro(self.client.get(reverse("inventario:exportar_productos")))["Productos"].iter_rows(min_row=FILA_ENCABEZADO + 1, values_only=True))
        self.assertEqual((productos[0][1], productos[0][5], productos[0][8]), ("Sobre GD01", 20, 80000))
        clientes = self.libro(self.client.get(reverse("gestion:exportar_clientes")))["Clientes"]
        self.assertEqual([c[0] for c in clientes.iter_rows(min_row=FILA_ENCABEZADO + 1, values_only=True)], ["cliente1", "TOTAL"])

    def test_reportes_del_periodo(self):
        self.vender([(self.sobre, 2)])
        self.client.force_login(self.admin)
        libro = self.libro(self.client.get(reverse("reportes:exportar"), {"desde": self.hoy, "hasta": self.hoy}))
        self.assertEqual(libro.sheetnames, ["Resumen", "Ingresos por canal", "Ingresos por medio de pago",
                                            "Ingresos por día", "Más vendidos", "Margen bruto", "Mermas y salidas",
                                            "Valor del inventario", "Regla 70-30"])
        resumen = {fila[0]: fila[1] for fila in libro["Resumen"].iter_rows(min_row=FILA_ENCABEZADO + 1, values_only=True)}
        self.assertEqual(resumen["Ingresos por ventas (con IVA)"], 8000)
        self.assertEqual((resumen["Ingresos netos (sin IVA)"], resumen["IVA de las ventas (19%)"]), (6723, 1277))
        self.assertEqual(list(libro["Ingresos por canal"].values)[FILA_ENCABEZADO][0], "Local (POS)")
