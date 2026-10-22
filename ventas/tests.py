from django.db import IntegrityError
from django.test import TestCase
from django.urls import reverse

from cuentas.models import Usuario
from inventario.models import Carta, Categoria, Expansion, MovimientoStock, Producto, StockCarta
from inventario.stock import StockInsuficiente, registrar_movimiento

from .models import Venta
from .servicios import (
    VentaError, anular_venta, calcular_iva, confirmar_pago, crear_venta, crear_venta_pendiente,
)

Tipo = MovimientoStock.Tipo
CLAVE = "clave-segura-123"
POS = Venta.Canal.POS
EFECTIVO = Venta.MedioPago.EFECTIVO


class DatosBase(TestCase):
    def setUp(self):
        self.admin = Usuario.objects.create_user("admin1", password=CLAVE, rol=Usuario.Rol.ADMINISTRADOR)
        self.vendedor = Usuario.objects.create_user("vendedor1", password=CLAVE, rol=Usuario.Rol.VENDEDOR)
        self.cliente = Usuario.objects.create_user("cliente1", password=CLAVE)

        expansion = Expansion.objects.create(codigo="GD01", nombre="Newtype Rising")
        categoria = Categoria.objects.create(nombre="Booster Box")
        self.producto = Producto.objects.create(nombre="Booster Box GD01", categoria=categoria, precio=89990)
        carta = Carta.objects.create(
            codigo="GD01-001", nombre="Gundam", expansion=expansion,
            rareza=Carta.Rareza.LEGEND_RARE, tipo=Carta.Tipo.UNIDAD,
        )
        self.stock_nm = StockCarta.objects.create(carta=carta, estado=StockCarta.Estado.NM, precio=15000)

        registrar_movimiento(self.producto, Tipo.ENTRADA, 5, self.admin)
        registrar_movimiento(self.stock_nm, Tipo.ENTRADA, 3, self.admin)

    def recargar(self):
        self.producto.refresh_from_db()
        self.stock_nm.refresh_from_db()


# --- IVA ---


class IvaTests(TestCase):
    def test_calcular_iva(self):
        self.assertEqual(calcular_iva(11900), (10000, 1900))
        self.assertEqual(calcular_iva(0), (0, 0))

    def test_neto_mas_iva_siempre_da_el_total(self):
        for total in (1, 990, 15000, 89990, 123457):
            neto, iva = calcular_iva(total)
            self.assertEqual(neto + iva, total)

    def test_redondeo_hacia_arriba_en_la_mitad(self):
        # 1785 / 1.19 = 1500 exacto; 1000 / 1.19 = 840.33 → 840
        self.assertEqual(calcular_iva(1785), (1500, 285))
        self.assertEqual(calcular_iva(1000), (840, 160))


# --- Servicios ---


class CrearVentaTests(DatosBase):
    def test_venta_pos_descuenta_stock_y_calcula_totales(self):
        venta = crear_venta(
            [(self.producto, 1), (self.stock_nm, 2)], self.vendedor, canal=POS, medio_pago=EFECTIVO
        )
        self.recargar()
        self.assertEqual((self.producto.stock, self.stock_nm.stock), (4, 1))
        self.assertEqual(venta.subtotal, 89990 + 30000)
        self.assertEqual(venta.total, 119990)
        self.assertEqual(venta.neto + venta.iva, venta.total)
        self.assertEqual(venta.estado, Venta.Estado.PAGADA)
        self.assertTrue(venta.entregada)
        self.assertEqual(venta.folio, f"V-{venta.pk:06d}")
        self.assertEqual(venta.detalles.count(), 2)

    def test_movimientos_llevan_el_folio(self):
        venta = crear_venta([(self.stock_nm, 1)], self.vendedor, canal=POS, medio_pago=EFECTIVO)
        movimiento = self.stock_nm.movimientos.get(tipo=Tipo.VENTA)
        self.assertEqual((movimiento.referencia, movimiento.cantidad), (venta.folio, -1))

    def test_detalle_guarda_precio_y_descripcion_del_momento(self):
        venta = crear_venta([(self.stock_nm, 1)], self.vendedor, canal=POS, medio_pago=EFECTIVO)
        self.stock_nm.precio = 99999
        self.stock_nm.save()
        detalle = venta.detalles.get()
        self.assertEqual(detalle.precio_unitario, 15000)
        self.assertIn("GD01-001", detalle.descripcion)

    def test_descuento(self):
        venta = crear_venta(
            [(self.stock_nm, 2)], self.vendedor, canal=POS, medio_pago=EFECTIVO, descuento=5000
        )
        self.assertEqual((venta.subtotal, venta.descuento, venta.total), (30000, 5000, 25000))
        self.assertEqual(calcular_iva(25000), (venta.neto, venta.iva))

    def test_descuento_mayor_al_subtotal_no_guarda_nada(self):
        with self.assertRaises(VentaError):
            crear_venta([(self.stock_nm, 1)], self.vendedor, canal=POS, medio_pago=EFECTIVO, descuento=20000)
        self.recargar()
        self.assertEqual(self.stock_nm.stock, 3)
        self.assertEqual(Venta.objects.count(), 0)

    def test_sin_stock_no_guarda_nada(self):
        # La primera línea tiene stock, la segunda no: no debe quedar nada a medias
        with self.assertRaises(StockInsuficiente):
            crear_venta(
                [(self.producto, 1), (self.stock_nm, 10)], self.vendedor, canal=POS, medio_pago=EFECTIVO
            )
        self.recargar()
        self.assertEqual((self.producto.stock, self.stock_nm.stock), (5, 3))
        self.assertEqual(Venta.objects.count(), 0)
        self.assertEqual(MovimientoStock.objects.filter(tipo=Tipo.VENTA).count(), 0)

    def test_venta_vacia(self):
        with self.assertRaises(VentaError):
            crear_venta([], self.vendedor, canal=POS, medio_pago=EFECTIVO)

    def test_folios_distintos(self):
        v1 = crear_venta([(self.stock_nm, 1)], self.vendedor, canal=POS, medio_pago=EFECTIVO)
        v2 = crear_venta([(self.stock_nm, 1)], self.vendedor, canal=POS, medio_pago=EFECTIVO)
        self.assertNotEqual(v1.folio, v2.folio)

    def test_bd_rechaza_totales_que_no_cuadran(self):
        with self.assertRaises(IntegrityError):
            Venta.objects.create(canal=POS, medio_pago=EFECTIVO, subtotal=100, descuento=0, total=50, neto=42, iva=8)


class AnularVentaTests(DatosBase):
    def test_anular_repone_stock(self):
        venta = crear_venta([(self.stock_nm, 2)], self.vendedor, canal=POS, medio_pago=EFECTIVO)
        anular_venta(venta, self.admin, "Error de cobro")
        self.recargar()
        venta.refresh_from_db()
        self.assertEqual(self.stock_nm.stock, 3)
        self.assertEqual(venta.estado, Venta.Estado.ANULADA)
        self.assertEqual((venta.anulada_por, venta.motivo_anulacion), (self.admin, "Error de cobro"))
        self.assertEqual(self.stock_nm.movimientos.get(tipo=Tipo.ANULACION).referencia, venta.folio)

    def test_no_se_anula_dos_veces(self):
        venta = crear_venta([(self.stock_nm, 1)], self.vendedor, canal=POS, medio_pago=EFECTIVO)
        anular_venta(venta, self.admin, "x")
        with self.assertRaises(VentaError):
            anular_venta(venta, self.admin, "x")
        self.recargar()
        self.assertEqual(self.stock_nm.stock, 3)

    def test_anular_exige_motivo(self):
        venta = crear_venta([(self.stock_nm, 1)], self.vendedor, canal=POS, medio_pago=EFECTIVO)
        with self.assertRaises(VentaError):
            anular_venta(venta, self.admin, "")


class VentaWebTests(DatosBase):
    def test_pendiente_no_descuenta_stock(self):
        venta = crear_venta_pendiente([(self.stock_nm, 2)], self.cliente)
        self.recargar()
        self.assertEqual(self.stock_nm.stock, 3)
        self.assertEqual((venta.estado, venta.canal, venta.medio_pago), ("PENDIENTE", "WEB", "WEBPAY"))
        self.assertFalse(venta.entregada)

    def test_pendiente_revisa_stock(self):
        with self.assertRaises(StockInsuficiente):
            crear_venta_pendiente([(self.stock_nm, 4)], self.cliente)

    def test_confirmar_pago_descuenta_stock(self):
        venta = crear_venta_pendiente([(self.stock_nm, 2)], self.cliente)
        self.assertTrue(confirmar_pago(venta))
        self.recargar()
        venta.refresh_from_db()
        self.assertEqual(self.stock_nm.stock, 1)
        self.assertEqual(venta.estado, Venta.Estado.PAGADA)

    def test_confirmar_sin_stock_anula_y_pide_reembolso(self):
        venta = crear_venta_pendiente([(self.producto, 1), (self.stock_nm, 3)], self.cliente)
        # Mientras el cliente pagaba, se vendió una carta en el local
        crear_venta([(self.stock_nm, 1)], self.vendedor, canal=POS, medio_pago=EFECTIVO)

        self.assertFalse(confirmar_pago(venta))
        self.recargar()
        venta.refresh_from_db()
        self.assertEqual(venta.estado, Venta.Estado.ANULADA)
        self.assertTrue(venta.requiere_reembolso)
        # No quedó descontado a medias el producto de la primera línea
        self.assertEqual((self.producto.stock, self.stock_nm.stock), (5, 2))

    def test_no_se_confirma_dos_veces(self):
        venta = crear_venta_pendiente([(self.stock_nm, 1)], self.cliente)
        confirmar_pago(venta)
        with self.assertRaises(VentaError):
            confirmar_pago(venta)

    def test_anular_pendiente_no_mueve_stock(self):
        venta = crear_venta_pendiente([(self.stock_nm, 1)], self.cliente)
        anular_venta(venta, self.admin, "Cliente abandonó el pago")
        self.assertEqual(self.stock_nm.movimientos.filter(tipo=Tipo.ANULACION).count(), 0)


# --- Vistas y permisos ---


class PosTests(DatosBase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.vendedor)

    def agregar(self, tipo, item, cantidad=1):
        return self.client.post(reverse("ventas:pos_agregar"), {"tipo": tipo, "item_id": item.pk, "cantidad": cantidad})

    def test_busqueda_encuentra_productos_y_cartas(self):
        respuesta = self.client.get(reverse("ventas:pos"), {"busqueda": "GD01"})
        self.assertEqual(list(respuesta.context["productos"]), [self.producto])
        self.assertEqual(list(respuesta.context["cartas"]), [self.stock_nm])

    def test_flujo_completo_pos(self):
        self.agregar("producto", self.producto, 1)
        self.agregar("carta", self.stock_nm, 2)
        respuesta = self.client.post(
            reverse("ventas:pos_confirmar"), {"medio_pago": "DEBITO", "descuento": 990, "cliente_nombre": "Juan"}
        )
        venta = Venta.objects.get()
        self.assertRedirects(respuesta, reverse("ventas:detalle_venta", args=[venta.pk]))
        self.assertEqual((venta.total, venta.medio_pago, venta.vendedor), (119000, "DEBITO", self.vendedor))
        self.assertEqual(self.client.session.get("carrito_pos"), None)
        self.recargar()
        self.assertEqual((self.producto.stock, self.stock_nm.stock), (4, 1))

    def test_no_agrega_mas_que_el_stock(self):
        self.agregar("carta", self.stock_nm, 2)
        self.agregar("carta", self.stock_nm, 2)
        self.assertEqual(self.client.session["carrito_pos"], {f"carta-{self.stock_nm.pk}": 2})

    def test_quitar_y_vaciar(self):
        self.agregar("producto", self.producto)
        self.agregar("carta", self.stock_nm)
        self.client.post(reverse("ventas:pos_quitar"), {"clave": f"producto-{self.producto.pk}"})
        self.assertEqual(list(self.client.session["carrito_pos"]), [f"carta-{self.stock_nm.pk}"])
        self.client.post(reverse("ventas:pos_vaciar"))
        self.assertNotIn("carrito_pos", self.client.session)

    def test_confirmar_carrito_vacio_muestra_error(self):
        respuesta = self.client.post(reverse("ventas:pos_confirmar"), {"medio_pago": "EFECTIVO", "descuento": 0})
        self.assertRedirects(respuesta, reverse("ventas:pos"))
        self.assertEqual(Venta.objects.count(), 0)

    def test_pos_no_acepta_webpay(self):
        self.agregar("carta", self.stock_nm)
        self.client.post(reverse("ventas:pos_confirmar"), {"medio_pago": "WEBPAY", "descuento": 0})
        self.assertEqual(Venta.objects.count(), 0)

    def test_acciones_del_carrito_solo_por_post(self):
        for nombre in ("pos_agregar", "pos_quitar", "pos_vaciar", "pos_confirmar"):
            self.assertEqual(self.client.get(reverse(f"ventas:{nombre}")).status_code, 405)


class PermisosVentasTests(DatosBase):
    def setUp(self):
        super().setUp()
        self.venta = crear_venta([(self.stock_nm, 1)], self.vendedor, canal=POS, medio_pago=EFECTIVO)

    def test_cliente_no_entra_al_pos_ni_a_ventas(self):
        self.client.force_login(self.cliente)
        for url in (reverse("ventas:pos"), reverse("ventas:lista_ventas"),
                    reverse("ventas:detalle_venta", args=[self.venta.pk])):
            self.assertEqual(self.client.get(url).status_code, 403)

    def test_anonimo_va_al_login(self):
        self.assertEqual(self.client.get(reverse("ventas:pos")).status_code, 302)

    def test_vendedor_ve_ventas_pero_no_anula(self):
        self.client.force_login(self.vendedor)
        self.assertEqual(self.client.get(reverse("ventas:lista_ventas")).status_code, 200)
        self.assertEqual(self.client.get(reverse("ventas:detalle_venta", args=[self.venta.pk])).status_code, 200)
        respuesta = self.client.post(reverse("ventas:anular_venta", args=[self.venta.pk]), {"motivo": "x"})
        self.assertEqual(respuesta.status_code, 403)
        self.venta.refresh_from_db()
        self.assertEqual(self.venta.estado, Venta.Estado.PAGADA)

    def test_admin_anula_desde_la_vista(self):
        self.client.force_login(self.admin)
        self.client.post(reverse("ventas:anular_venta", args=[self.venta.pk]), {"motivo": "Devolución"})
        self.venta.refresh_from_db()
        self.recargar()
        self.assertEqual(self.venta.estado, Venta.Estado.ANULADA)
        self.assertEqual(self.stock_nm.stock, 3)

    def test_lista_suma_solo_pagadas(self):
        crear_venta([(self.producto, 1)], self.vendedor, canal=POS, medio_pago=EFECTIVO)
        anular_venta(self.venta, self.admin, "x")
        self.client.force_login(self.vendedor)
        respuesta = self.client.get(reverse("ventas:lista_ventas"))
        self.assertEqual((respuesta.context["cantidad_pagadas"], respuesta.context["monto_pagadas"]), (1, 89990))

    def test_cliente_solo_ve_sus_compras(self):
        propia = crear_venta(
            [(self.stock_nm, 1)], self.vendedor, canal=POS, medio_pago=EFECTIVO, cliente=self.cliente
        )
        self.client.force_login(self.cliente)
        respuesta = self.client.get(reverse("ventas:mis_compras"))
        self.assertEqual(list(respuesta.context["pagina"]), [propia])
        self.assertEqual(self.client.get(reverse("ventas:detalle_compra", args=[propia.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("ventas:detalle_compra", args=[self.venta.pk])).status_code, 404)
