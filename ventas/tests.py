from datetime import timedelta
from unittest.mock import patch

from django.core import mail

from django.db import IntegrityError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from compras.models import CartaBuscada, Cita, ItemCita
from compras.servicios import CompraError, registrar_compra
from cuentas.models import Usuario
from inventario.models import Carta, Categoria, Expansion, MovimientoStock, Producto, StockCarta
from inventario.stock import StockInsuficiente, registrar_movimiento

from . import caja
from .caja import CajaError, cerrar_caja, resumen_del_dia
from .models import CierreCaja, MovimientoCaja, ReaperturaCaja, Venta, ventas_con_retiro
from .servicios import (
    VentaError, anular_venta, calcular_iva, confirmar_pago, crear_venta, crear_venta_pendiente, marcar_entregada,
    marcar_lista_para_retiro, marcar_reembolsada,
)
from config.excel import TIPO_XLSX
from config.pruebas import abrir_caja
from ventas.models import AperturaCaja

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
    def setUp(self):
        super().setUp()
        abrir_caja()  # sin caja abierta no se vende en el local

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
    def setUp(self):
        super().setUp()
        abrir_caja()  # sin caja abierta no se vende en el local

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
    def setUp(self):
        super().setUp()
        abrir_caja()  # sin caja abierta no se vende en el local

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
        abrir_caja()  # sin caja abierta no se vende en el local

    def agregar(self, tipo, item, cantidad=1):
        return self.client.post(reverse("ventas:pos_agregar"), {"tipo": tipo, "item_id": item.pk, "cantidad": cantidad})

    def test_busqueda_encuentra_productos_y_cartas(self):
        respuesta = self.client.get(reverse("ventas:pos"), {"busqueda": "GD01"})
        self.assertEqual(list(respuesta.context["productos"]), [self.producto])
        self.assertEqual(list(respuesta.context["cartas"]), [self.stock_nm])

    def test_despues_de_agregar_siguen_los_resultados(self):
        """Para agregar varios sobres seguidos: la búsqueda se conserva y queda seleccionada."""
        respuesta = self.client.post(reverse("ventas:pos_agregar"),
                                     {"tipo": "producto", "item_id": self.producto.pk, "cantidad": 1, "busqueda": "GD01"})
        self.assertRedirects(respuesta, reverse("ventas:pos") + "?busqueda=GD01&seguir=1", fetch_redirect_response=False)
        pagina = self.client.get(respuesta.url)
        self.assertEqual(list(pagina.context["productos"]), [self.producto])  # los resultados siguen
        self.assertContains(pagina, "data-seleccionar")
        self.assertContains(pagina, "Agregado:")
        # Los botones del carrito también vuelven con la búsqueda
        clave = f"producto-{self.producto.pk}"
        respuesta = self.client.post(reverse("ventas:pos_cantidad"), {"clave": clave, "cantidad": 2, "busqueda": "GD01"})
        self.assertRedirects(respuesta, reverse("ventas:pos") + "?busqueda=GD01&seguir=1")
        # Sin búsqueda, vuelve al POS limpio como antes
        self.assertRedirects(self.agregar("producto", self.producto, 1), reverse("ventas:pos"))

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
        abrir_caja()  # sin caja abierta no se vende en el local
        self.venta = crear_venta([(self.stock_nm, 1)], self.vendedor, canal=POS, medio_pago=EFECTIVO)

    def test_cliente_no_entra_al_pos_ni_a_ventas(self):
        self.client.force_login(self.cliente)
        for url in (reverse("ventas:pos"), reverse("ventas:lista_ventas"),
                    reverse("ventas:detalle_venta", args=[self.venta.pk])):
            self.assertEqual(self.client.get(url).status_code, 403)

    def test_anonimo_va_al_login(self):
        self.assertEqual(self.client.get(reverse("ventas:pos")).status_code, 302)

    def test_comprobante_con_total_destacado_y_registro_para_el_personal(self):
        anular_venta(self.venta, self.admin, "Error de digitación")
        self.client.force_login(self.vendedor)
        respuesta = self.client.get(reverse("ventas:detalle_venta", args=[self.venta.pk]))
        self.assertContains(respuesta, 'class="comprobante-total"')
        self.assertContains(respuesta, "Registro de la venta")
        self.assertContains(respuesta, f"<td>{self.admin.username}</td>")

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
        self.assertRedirects(self.client.get(reverse("ventas:detalle_compra", args=[self.venta.pk])), reverse("ventas:mis_compras"))


# --- Etapa 3b: cierre de caja ---


class CierreCajaTests(DatosBase):
    def setUp(self):
        super().setUp()
        abrir_caja()  # sin caja abierta no se vende en el local

    def vender(self, cantidad, medio, item=None):
        return crear_venta([(item or self.stock_nm, cantidad)], self.vendedor, canal=POS, medio_pago=medio)

    def test_resumen_por_medio_de_pago(self):
        self.vender(1, EFECTIVO)
        self.vender(1, Venta.MedioPago.DEBITO)
        anulada = self.vender(1, Venta.MedioPago.CREDITO, self.producto)
        anular_venta(anulada, self.admin, "x")
        web = crear_venta_pendiente([(self.producto, 1)], self.cliente)
        confirmar_pago(web)

        resumen = resumen_del_dia(timezone.localdate())
        # Ventas registradas en el local (también la que se anuló después: el dinero entró a la caja;
        # su devolución se resta el día en que se registra)
        self.assertEqual(resumen["cantidad_ventas"], 3)
        self.assertEqual((resumen["total_efectivo"], resumen["total_debito"], resumen["total_credito"]), (15000, 15000, 89990))
        self.assertEqual(resumen["total_ventas"], 119990)
        self.assertEqual((resumen["anuladas_cantidad"], resumen["anuladas_total"]), (1, 89990))
        self.assertEqual((resumen["web_cantidad"], resumen["web_total"]), (1, 89990))
        self.assertEqual(resumen["devoluciones_otros"], 0)  # la devolución quedó pendiente en Reembolsos

    def test_cierre_que_cuadra(self):
        self.vender(2, EFECTIVO)
        AperturaCaja.objects.filter(fecha=timezone.localdate()).update(efectivo_inicial=20000)
        cierre = cerrar_caja(self.vendedor, efectivo_contado=50000)
        self.assertEqual((cierre.total_efectivo, cierre.efectivo_esperado, cierre.diferencia), (30000, 50000, 0))
        self.assertEqual(cierre.fecha, timezone.localdate())

    def test_diferencia_exige_observacion(self):
        self.vender(1, EFECTIVO)
        with self.assertRaises(CajaError):
            cerrar_caja(self.vendedor, efectivo_contado=14000)
        cierre = cerrar_caja(self.vendedor, efectivo_contado=14000, observacion="Vuelto mal dado")
        self.assertEqual(cierre.diferencia, -1000)

    def test_no_se_cierra_dos_veces(self):
        cerrar_caja(self.vendedor, efectivo_contado=0)
        with self.assertRaises(CajaError):
            cerrar_caja(self.admin, efectivo_contado=0)

    def test_con_caja_cerrada_no_se_vende_en_pos(self):
        cerrar_caja(self.vendedor, efectivo_contado=0)
        with self.assertRaises(VentaError):
            self.vender(1, EFECTIVO)
        self.recargar()
        self.assertEqual(self.stock_nm.stock, 3)
        # La web sigue vendiendo: no pasa por la caja física
        venta = crear_venta_pendiente([(self.stock_nm, 1)], self.cliente)
        self.assertTrue(confirmar_pago(venta))

    def comprar_a_cliente(self, precio, medio):
        """Compra de 1 carta a un cliente (la carta del stock NM), pagada con `medio`."""
        buscada = CartaBuscada.objects.create(
            carta=self.stock_nm.carta, cantidad=5, porcentaje=80,
            vigente_hasta=timezone.now() + timedelta(days=7), creada_por=self.admin,
        )
        cita = Cita.objects.create(cliente=self.cliente, fecha_hora=timezone.now() + timedelta(hours=Cita.objects.count() + 1))
        item = ItemCita.objects.create(cita=cita, carta_buscada=buscada, cantidad=1)
        return registrar_compra(cita, [(item, 1, "NM", precio, None)], medio, self.vendedor)

    def test_compras_en_efectivo_se_restan_de_la_caja(self):
        self.vender(2, EFECTIVO)
        self.comprar_a_cliente(8000, "EFECTIVO")
        self.comprar_a_cliente(5000, "TRANSFERENCIA")
        resumen = resumen_del_dia(timezone.localdate())
        self.assertEqual((resumen["compras_efectivo"], resumen["compras_transferencia"]), (8000, 5000))
        AperturaCaja.objects.filter(fecha=timezone.localdate()).update(efectivo_inicial=20000)
        cierre = cerrar_caja(self.vendedor, efectivo_contado=42000)
        self.assertEqual((cierre.compras_efectivo, cierre.efectivo_esperado, cierre.diferencia), (8000, 42000, 0))

    def test_con_caja_cerrada_no_se_paga_en_efectivo(self):
        cerrar_caja(self.vendedor, efectivo_contado=0)
        with self.assertRaises(CompraError):
            self.comprar_a_cliente(8000, "EFECTIVO")
        self.assertEqual(self.comprar_a_cliente(8000, "TRANSFERENCIA").total, 8000)

    def test_bd_rechaza_diferencia_mal_calculada(self):
        with self.assertRaises(IntegrityError):
            CierreCaja.objects.create(
                fecha=timezone.localdate(), cantidad_ventas=0, total_efectivo=1000, total_debito=0,
                total_credito=0, total_transferencia=0, efectivo_inicial=0, efectivo_contado=1000,
                diferencia=500, usuario=self.vendedor,
            )


class VistasCierreCajaTests(DatosBase):
    def setUp(self):
        super().setUp()
        abrir_caja()  # sin caja abierta no se vende en el local

    def test_vendedor_cierra_desde_la_vista(self):
        AperturaCaja.objects.filter(fecha=timezone.localdate()).update(efectivo_inicial=5000)
        crear_venta([(self.stock_nm, 1)], self.vendedor, canal=POS, medio_pago=EFECTIVO)
        self.client.force_login(self.vendedor)
        respuesta = self.client.get(reverse("ventas:cierre_caja"))
        self.assertEqual(respuesta.context["resumen"]["total_efectivo"], 15000)
        # El efectivo contado viene propuesto con lo que el sistema espera (5.000 de fondo + 15.000)
        self.assertEqual(respuesta.context["form"].initial["efectivo_contado"], 20000)

        respuesta = self.client.post(
            reverse("ventas:cierre_caja"), {"efectivo_inicial": 5000, "efectivo_contado": 20000, "observacion": ""}
        )
        cierre = CierreCaja.objects.get()
        self.assertRedirects(respuesta, reverse("ventas:detalle_cierre", args=[cierre.pk]))
        self.assertEqual(cierre.usuario, self.vendedor)
        # Si ya está cerrada, la página lleva al cierre
        self.assertRedirects(self.client.get(reverse("ventas:cierre_caja")), reverse("ventas:detalle_cierre", args=[cierre.pk]))

    def test_vista_muestra_error_de_diferencia(self):
        self.client.force_login(self.vendedor)
        respuesta = self.client.post(reverse("ventas:cierre_caja"), {"efectivo_inicial": 0, "efectivo_contado": 500})
        self.assertContains(respuesta, "explícala en la observación")
        self.assertFalse(CierreCaja.objects.exists())

    def test_pos_rechaza_venta_con_caja_cerrada(self):
        cerrar_caja(self.vendedor, efectivo_contado=0)
        self.client.force_login(self.vendedor)
        self.assertTrue(self.client.get(reverse("ventas:pos")).context["caja_cerrada"])
        self.client.post(reverse("ventas:pos_agregar"), {"tipo": "carta", "item_id": self.stock_nm.pk, "cantidad": 1})
        self.client.post(reverse("ventas:pos_confirmar"), {"medio_pago": "EFECTIVO", "descuento": 0})
        self.assertEqual(Venta.objects.count(), 0)

    def test_historial_y_reabrir_solo_admin(self):
        cierre = cerrar_caja(self.vendedor, efectivo_contado=0)
        self.client.force_login(self.vendedor)
        self.assertEqual(self.client.get(reverse("ventas:lista_cierres")).status_code, 403)
        self.assertEqual(self.client.post(reverse("ventas:reabrir_caja", args=[cierre.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse("ventas:detalle_cierre", args=[cierre.pk])).status_code, 200)

        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse("ventas:lista_cierres")).status_code, 200)
        self.assertEqual(self.client.get(reverse("ventas:reabrir_caja", args=[cierre.pk])).status_code, 405)
        self.client.post(reverse("ventas:reabrir_caja", args=[cierre.pk]))  # sin motivo no se reabre
        self.assertTrue(CierreCaja.objects.exists())
        self.client.post(reverse("ventas:reabrir_caja", args=[cierre.pk]), {"motivo": "Faltó registrar una venta"})
        self.assertFalse(CierreCaja.objects.exists())
        reapertura = ReaperturaCaja.objects.get()
        self.assertEqual((reapertura.usuario, reapertura.cerrado_por, reapertura.motivo),
                         (self.admin, self.vendedor, "Faltó registrar una venta"))
        self.assertContains(self.client.get(reverse("ventas:lista_cierres")), "Faltó registrar una venta")
        crear_venta([(self.stock_nm, 1)], self.vendedor, canal=POS, medio_pago=EFECTIVO)  # se puede vender otra vez

    def test_vendedor_no_ve_cierres_de_otros_dias(self):
        antiguo = CierreCaja.objects.create(
            fecha=timezone.localdate() - timedelta(days=1), cantidad_ventas=0, total_efectivo=0, total_debito=0,
            total_credito=0, total_transferencia=0, efectivo_inicial=0, efectivo_contado=0, diferencia=0,
            usuario=self.vendedor,
        )
        self.client.force_login(self.vendedor)
        self.assertEqual(self.client.get(reverse("ventas:detalle_cierre", args=[antiguo.pk])).status_code, 403)
        # Un cierre de otro día no se reabre
        self.client.force_login(self.admin)
        respuesta = self.client.post(reverse("ventas:reabrir_caja", args=[antiguo.pk]), follow=True)
        self.assertContains(respuesta, "Solo se puede reabrir la caja de hoy")
        self.assertTrue(CierreCaja.objects.filter(pk=antiguo.pk).exists())

    def test_cliente_no_accede(self):
        self.client.force_login(self.cliente)
        self.assertEqual(self.client.get(reverse("ventas:cierre_caja")).status_code, 403)


# --- Caja: apertura, ingresos y retiros de efectivo, devoluciones y libro de caja ---

INGRESO, RETIRO = MovimientoCaja.Tipo.INGRESO, MovimientoCaja.Tipo.RETIRO
Motivo = MovimientoCaja.Motivo


class CajaMovimientosTests(DatosBase):
    def vender(self, medio=EFECTIVO, **extra):
        return crear_venta([(self.stock_nm, 1)], self.vendedor, canal=POS, medio_pago=medio, **extra)

    def test_sin_abrir_la_caja_no_se_vende_y_se_abre_una_sola_vez(self):
        with self.assertRaisesMessage(VentaError, "no está abierta"):
            self.vender()
        apertura = caja.abrir_caja(self.vendedor, 10000, "Fondo de siempre")
        self.assertEqual((caja.estado_caja(), apertura.efectivo_inicial), (caja.ABIERTA, 10000))
        with self.assertRaises(CajaError):
            caja.abrir_caja(self.admin, 5000)
        self.assertEqual(caja.fondo_sugerido(), 10000)  # la próxima apertura propone el mismo fondo
        self.vender()

    def test_ingresos_y_retiros_cambian_el_efectivo_esperado(self):
        caja.abrir_caja(self.vendedor, 10000)
        self.vender()  # 15.000 en efectivo
        caja.registrar_movimiento_caja(self.vendedor, INGRESO, Motivo.SENCILLO, 5000, "Monedas")
        caja.registrar_movimiento_caja(self.admin, RETIRO, Motivo.RETIRO_DUENO, 20000)
        resumen = resumen_del_dia(timezone.localdate())
        self.assertEqual((resumen["ingresos_efectivo"], resumen["retiros_efectivo"]), (5000, 20000))
        self.assertEqual(resumen["efectivo_esperado"], 10000)  # 10.000 + 15.000 + 5.000 − 20.000

        with self.assertRaisesMessage(CajaError, "no alcanza"):  # no se saca más de lo que hay
            caja.registrar_movimiento_caja(self.admin, RETIRO, Motivo.DEPOSITO, 10001)
        with self.assertRaises(CajaError):  # un motivo de ingreso no sirve para un retiro
            caja.registrar_movimiento_caja(self.admin, RETIRO, Motivo.SENCILLO, 1000)
        with self.assertRaisesMessage(CajaError, "Explica"):  # «Otro» exige detalle
            caja.registrar_movimiento_caja(self.admin, RETIRO, Motivo.OTRO_RETIRO, 1000)

        cierre = cerrar_caja(self.vendedor, efectivo_contado=10000)
        self.assertEqual((cierre.ingresos_efectivo, cierre.retiros_efectivo, cierre.diferencia), (5000, 20000, 0))
        with self.assertRaises(CajaError):  # con la caja cerrada no hay movimientos
            caja.registrar_movimiento_caja(self.vendedor, INGRESO, Motivo.SENCILLO, 1000)

    def test_vuelto_y_efectivo_insuficiente(self):
        caja.abrir_caja(self.vendedor, 0)
        venta = self.vender(efectivo_recibido=20000)
        self.assertEqual(venta.vuelto, 5000)
        with self.assertRaisesMessage(VentaError, "El cliente pagó $10.000"):
            self.vender(efectivo_recibido=10000)
        self.recargar()
        self.assertEqual(self.stock_nm.stock, 2)  # la venta rechazada no descontó stock

    def test_devolucion_en_efectivo_sale_de_la_caja(self):
        caja.abrir_caja(self.vendedor, 5000)
        venta = self.vender()
        anular_venta(venta, self.admin, "Se equivocó de carta", devolucion=Venta.MedioReembolso.EFECTIVO)
        venta.refresh_from_db()
        self.assertEqual((venta.reembolsada, venta.medio_reembolso), (True, Venta.MedioReembolso.EFECTIVO))
        resumen = resumen_del_dia(timezone.localdate())
        self.assertEqual((resumen["devoluciones_efectivo"], resumen["efectivo_esperado"]), (15000, 5000))

        # Sin devolución en el momento queda pendiente; no se devuelve en efectivo más de lo que hay
        otra = self.vender(Venta.MedioPago.DEBITO)
        anular_venta(otra, self.admin, "Error")
        otra.refresh_from_db()
        self.assertTrue(otra.requiere_reembolso and not otra.reembolsada)
        with self.assertRaisesMessage(VentaError, "no alcanza"):
            marcar_reembolsada(otra, self.admin, Venta.MedioReembolso.EFECTIVO)
        marcar_reembolsada(otra, self.admin, Venta.MedioReembolso.TARJETA)  # reversa en la máquina
        with self.assertRaises(VentaError):  # Webpay no corresponde a una venta del local
            anular_venta(self.vender(), self.admin, "x", devolucion=Venta.MedioReembolso.WEBPAY)

    def test_libro_de_caja_junta_todo_el_efectivo(self):
        caja.abrir_caja(self.vendedor, 10000)
        venta = self.vender()
        caja.registrar_movimiento_caja(self.admin, RETIRO, Motivo.GASTO, 3000, "Bolsas")
        anular_venta(venta, self.admin, "Error", devolucion=Venta.MedioReembolso.EFECTIVO)
        cerrar_caja(self.vendedor, efectivo_contado=7000)
        hoy = timezone.localdate()
        filas = caja.libro_de_caja(hoy, hoy)
        self.assertEqual(sorted(f["clase"] for f in filas), ["apertura", "cierre", "devolucion", "retiro", "venta"])
        self.assertEqual(sum(f["entrada"] for f in filas) - sum(f["salida"] for f in filas), 7000)

    def test_la_reapertura_se_ve_en_la_caja_y_en_el_libro(self):
        caja.abrir_caja(self.vendedor, 10000)
        cierre = cerrar_caja(self.vendedor, efectivo_contado=10000)
        caja.reabrir_caja(cierre, self.admin, "Faltó registrar una venta")
        hoy = timezone.localdate()
        reapertura = next(f for f in caja.libro_de_caja(hoy, hoy) if f["clase"] == "reapertura")
        self.assertIn("Faltó registrar una venta. Anuló el cierre", reapertura["detalle"])
        self.assertIn("contado $10.000", reapertura["detalle"])
        self.client.force_login(self.vendedor)
        respuesta = self.client.get(reverse("ventas:caja"))
        self.assertContains(respuesta, "La caja se reabrió hoy")
        self.assertContains(respuesta, "Reapertura de caja")


class VistasCajaTests(DatosBase):
    def test_abrir_registrar_retiro_y_ver_libro(self):
        self.client.force_login(self.vendedor)
        self.assertContains(self.client.get(reverse("ventas:caja")), "Abrir caja")
        self.client.post(reverse("ventas:abrir_caja"), {"efectivo_inicial": 20000, "observacion": ""})
        self.assertEqual(caja.estado_caja(), caja.ABIERTA)

        url = reverse("ventas:movimiento_caja", args=["retiro"])
        self.assertContains(self.client.get(url), "Retiro del dueño")
        respuesta = self.client.post(url, {"motivo": "RETIRO_DUENO", "monto": 50000, "detalle": ""})
        self.assertContains(respuesta, "no alcanza")  # solo hay 20.000
        respuesta = self.client.post(url, {"motivo": "RETIRO_DUENO", "monto": 15000, "detalle": "Pago de luz"})
        self.assertRedirects(respuesta, reverse("ventas:caja"))
        self.assertEqual(MovimientoCaja.objects.get().usuario, self.vendedor)

        self.assertEqual(self.client.get(reverse("ventas:libro_caja")).status_code, 403)  # solo el dueño
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse("ventas:libro_caja")), "Retiro del dueño")
        excel = self.client.get(reverse("ventas:libro_caja"), {"exportar": 1})
        self.assertEqual(excel["Content-Type"], TIPO_XLSX)

    def test_el_cierre_viene_prellenado_con_lo_esperado(self):
        abrir_caja(efectivo_inicial=5000)
        crear_venta([(self.stock_nm, 1)], self.vendedor, canal=POS, medio_pago=EFECTIVO)
        self.client.force_login(self.vendedor)
        respuesta = self.client.get(reverse("ventas:cierre_caja"))
        self.assertEqual(respuesta.context["form"].initial["efectivo_contado"], 20000)


# --- Retiro en tienda y reembolsos (ventas web) ---


class DatosWeb(DatosBase):
    def compra_web(self, cantidad=1):
        venta = crear_venta_pendiente([(self.stock_nm, cantidad)], self.cliente)
        confirmar_pago(venta)
        venta.refresh_from_db()
        return venta


class RetiroReembolsoTests(DatosWeb):
    def setUp(self):
        super().setUp()
        abrir_caja()  # sin caja abierta no se vende en el local

    def test_flujo_lista_y_entregada(self):
        venta = self.compra_web()
        self.assertEqual(venta.estado_retiro, "En preparación")
        venta = marcar_lista_para_retiro(venta, self.vendedor)
        self.assertEqual(venta.estado_retiro, "Lista para retiro")
        venta = marcar_entregada(venta, self.vendedor)
        self.assertEqual((venta.estado_retiro, venta.entregada_por), ("Entregada", self.vendedor))
        self.assertIsNotNone(venta.fecha_entrega)

    def test_queda_registrado_quien_preparo_y_quien_entrego(self):
        venta = marcar_lista_para_retiro(self.compra_web(), self.vendedor)
        venta = marcar_entregada(venta, self.admin)
        self.assertEqual((venta.preparada_por, venta.entregada_por), (self.vendedor, self.admin))

        # Entregada sin marcar «Lista»: quien entrega también la sacó de bodega
        directa = marcar_entregada(self.compra_web(), self.admin)
        self.assertEqual((directa.preparada_por, directa.entregada_por), (self.admin, self.admin))
        self.assertIsNotNone(directa.fecha_lista_retiro)

    def test_retiros_y_comprobante_muestran_quien_preparo(self):
        venta = marcar_lista_para_retiro(self.compra_web(), self.vendedor)
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse("ventas:retiros")), f"<td>{self.vendedor.username}</td>", html=True)
        self.client.post(reverse("ventas:entregar", args=[venta.pk]))
        respuesta = self.client.get(reverse("ventas:retiros"), {"estado": "entregada"})
        self.assertEqual(list(respuesta.context["pagina"]), [venta])
        self.assertContains(respuesta, f"<td>{self.vendedor.username}</td>", html=True)
        comprobante = self.client.get(reverse("ventas:detalle_venta", args=[venta.pk]))
        self.assertContains(comprobante, "Preparada (sacada de bodega)")

        # El cliente no ve quién preparó su pedido
        self.client.force_login(self.cliente)
        detalle = self.client.get(reverse("ventas:detalle_compra", args=[venta.pk]))
        self.assertNotContains(detalle, "Preparada (sacada de bodega)")

    def test_la_vista_marcar_lista_guarda_al_usuario(self):
        venta = self.compra_web()
        self.client.force_login(self.vendedor)
        self.client.post(reverse("ventas:marcar_lista", args=[venta.pk]))
        venta.refresh_from_db()
        self.assertEqual(venta.preparada_por, self.vendedor)

    def test_no_se_entrega_dos_veces_ni_se_marca_lista_dos_veces(self):
        venta = self.compra_web()
        marcar_lista_para_retiro(venta, self.vendedor)
        with self.assertRaises(VentaError):
            marcar_lista_para_retiro(venta, self.vendedor)
        marcar_entregada(venta, self.vendedor)
        with self.assertRaises(VentaError):
            marcar_entregada(venta, self.vendedor)

    def test_solo_ventas_web_pagadas(self):
        en_local = crear_venta([(self.stock_nm, 1)], self.vendedor, canal=POS, medio_pago=EFECTIVO)
        pendiente = crear_venta_pendiente([(self.stock_nm, 1)], self.cliente)
        for venta in (en_local, pendiente):
            with self.assertRaises(VentaError):
                marcar_entregada(venta, self.vendedor)

    def test_anular_venta_web_pagada_queda_para_reembolso(self):
        venta = anular_venta(self.compra_web(), self.admin, "Cliente se arrepintió")
        self.assertTrue(venta.requiere_reembolso)
        # En el local también hay que devolver el dinero: sin indicar cómo, queda pendiente en Reembolsos
        en_local = anular_venta(
            crear_venta([(self.producto, 1)], self.vendedor, canal=POS, medio_pago=EFECTIVO), self.admin, "x"
        )
        self.assertTrue(en_local.requiere_reembolso)
        self.assertFalse(en_local.reembolsada)
        # Indicando la devolución en el momento, queda registrada (en efectivo sale de la caja de hoy)
        devuelta = anular_venta(
            crear_venta([(self.producto, 1)], self.vendedor, canal=POS, medio_pago=EFECTIVO), self.admin, "x",
            devolucion=Venta.MedioReembolso.EFECTIVO,
        )
        self.assertTrue(devuelta.reembolsada)
        self.assertEqual(devuelta.medio_reembolso, Venta.MedioReembolso.EFECTIVO)

    def test_marcar_reembolsada(self):
        venta = anular_venta(self.compra_web(), self.admin, "Sin stock")
        venta = marcar_reembolsada(venta, self.admin)
        self.assertTrue(venta.reembolsada)
        self.assertEqual(venta.reembolsada_por, self.admin)
        with self.assertRaises(VentaError):
            marcar_reembolsada(venta, self.admin)

    def test_no_se_reembolsa_lo_que_no_lo_requiere(self):
        venta = crear_venta([(self.stock_nm, 1)], self.vendedor, canal=POS, medio_pago=EFECTIVO)
        with self.assertRaises(VentaError):
            marcar_reembolsada(venta, self.admin)
        with self.assertRaises(IntegrityError):
            Venta.objects.filter(pk=venta.pk).update(reembolsada=True)

    def test_inscripcion_web_a_torneo_no_se_retira(self):
        from torneos.servicios import crear_torneo, inscribir_web

        torneo = crear_torneo(
            {"nombre": "Torneo semanal", "fecha_hora": timezone.now() + timedelta(days=3), "cupos": 4},
            precio=5000, usuario=self.admin,
        )
        inscripcion = inscribir_web(torneo, self.cliente)
        confirmar_pago(inscripcion.venta)
        compra = self.compra_web()
        self.assertEqual(list(ventas_con_retiro()), [compra])


class VistasRetiroReembolsoTests(DatosWeb):
    def setUp(self):
        super().setUp()
        abrir_caja()  # sin caja abierta no se vende en el local

    def test_personal_ve_retiros_y_entrega(self):
        venta = self.compra_web()
        self.client.force_login(self.vendedor)
        respuesta = self.client.get(reverse("ventas:retiros"))
        self.assertEqual(list(respuesta.context["pagina"]), [venta])

        self.client.post(reverse("ventas:marcar_lista", args=[venta.pk]))
        self.client.post(reverse("ventas:entregar", args=[venta.pk]))
        venta.refresh_from_db()
        self.assertTrue(venta.entregada)
        self.assertIsNotNone(venta.fecha_lista_retiro)
        self.assertEqual(list(self.client.get(reverse("ventas:retiros")).context["pagina"]), [])

    def test_permisos_de_retiros_y_reembolsos(self):
        venta = self.compra_web()
        self.client.force_login(self.cliente)
        self.assertEqual(self.client.get(reverse("ventas:retiros")).status_code, 403)
        self.assertEqual(self.client.post(reverse("ventas:entregar", args=[venta.pk])).status_code, 403)

        self.client.force_login(self.vendedor)
        self.assertEqual(self.client.get(reverse("ventas:reembolsos")).status_code, 403)
        self.assertEqual(self.client.post(reverse("ventas:reembolsar", args=[venta.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse("ventas:entregar", args=[venta.pk])).status_code, 405)

    def test_admin_registra_reembolso(self):
        venta = anular_venta(self.compra_web(), self.admin, "Sin stock")
        self.client.force_login(self.admin)
        self.assertEqual(list(self.client.get(reverse("ventas:reembolsos")).context["pendientes"]), [venta])
        self.client.post(reverse("ventas:reembolsar", args=[venta.pk]))
        venta.refresh_from_db()
        self.assertTrue(venta.reembolsada)

    def test_pedido_listo_envia_correo_al_cliente(self):
        self.cliente.email = "cliente@correo.cl"
        self.cliente.save()
        venta = self.compra_web()
        with self.captureOnCommitCallbacks(execute=True):
            marcar_lista_para_retiro(venta, self.vendedor)
        self.assertEqual(len(mail.outbox), 1)
        correo = mail.outbox[0]
        self.assertEqual(correo.to, ["cliente@correo.cl"])
        self.assertIn(venta.folio, correo.subject)
        self.assertIn(reverse("ventas:detalle_compra", args=[venta.pk]), correo.body)

    def test_correo_de_pago_confirmado_y_sin_stock(self):
        self.cliente.email = "cliente@correo.cl"
        self.cliente.save()
        with self.captureOnCommitCallbacks(execute=True):
            venta = self.compra_web()
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn(f"{venta.folio} confirmada", mail.outbox[0].subject)
        self.assertIn("listo para retiro", mail.outbox[0].body)

        pendiente = crear_venta_pendiente([(self.stock_nm, 1)], self.cliente)
        self.stock_nm.refresh_from_db()
        registrar_movimiento(self.stock_nm, MovimientoStock.Tipo.SALIDA, self.stock_nm.stock, self.admin)  # se agota
        with self.captureOnCommitCallbacks(execute=True):
            self.assertFalse(confirmar_pago(pendiente))
        self.assertEqual(len(mail.outbox), 2)
        self.assertIn("devolverá", mail.outbox[1].body)

    def test_sin_correo_o_con_falla_igual_queda_lista(self):
        self.cliente.email = ""
        self.cliente.save()
        with self.captureOnCommitCallbacks(execute=True):
            marcar_lista_para_retiro(self.compra_web(), self.vendedor)
        self.assertEqual(len(mail.outbox), 0)

        self.cliente.email = "cliente@correo.cl"
        self.cliente.save()
        venta = self.compra_web()
        with patch("config.correos.send_mail", side_effect=OSError("puerto bloqueado")), \
                self.assertLogs("config.correos", level="ERROR"):
            with self.captureOnCommitCallbacks(execute=True):
                marcar_lista_para_retiro(venta, self.vendedor)
        venta.refresh_from_db()
        self.assertIsNotNone(venta.fecha_lista_retiro)

    def test_cliente_ve_su_pedido_listo_para_retiro(self):
        venta = marcar_lista_para_retiro(self.compra_web(), self.vendedor)
        self.client.force_login(self.cliente)
        self.assertContains(self.client.get(reverse("ventas:mis_compras")), "Lista para retiro")
        self.assertContains(self.client.get(reverse("ventas:detalle_compra", args=[venta.pk])), "Lista para retiro")
