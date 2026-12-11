from datetime import timedelta
from unittest import mock

from django.core import mail
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from transbank.error.transbank_error import TransbankError

from cuentas.models import Usuario
from inventario.models import Carta, Categoria, Expansion, MovimientoStock, Producto, StockCarta
from inventario.stock import cambiar_precio, registrar_movimiento
from torneos.servicios import crear_torneo
from ventas.models import Venta
from ventas.servicios import crear_venta

from . import carrito, webpay
from .deseos import agregar_deseo
from .models import Deseo, ItemCarrito, PagoWebpay
from config.pruebas import abrir_caja

ENTRADA = MovimientoStock.Tipo.ENTRADA


class DatosCatalogo(TestCase):
    def setUp(self):
        self.admin = Usuario.objects.create_user("admin1", password="clave-segura-123", rol=Usuario.Rol.ADMINISTRADOR)
        self.gd01 = Expansion.objects.create(codigo="GD01", nombre="Newtype Rising")
        self.gd02 = Expansion.objects.create(codigo="GD02", nombre="Dual Impact")
        self.sobres = Categoria.objects.create(nombre="Booster Pack")

    def crear_carta(self, codigo, nombre, estados, expansion=None, color=Carta.Color.AZUL, activo=True):
        """`estados`: lista de (estado, precio, stock)."""
        carta = Carta.objects.create(
            codigo=codigo, nombre=nombre, expansion=expansion or self.gd01, rareza=Carta.Rareza.RARA,
            tipo=Carta.Tipo.UNIDAD, color=color, activo=activo,
        )
        for estado, precio, stock in estados:
            stock_carta = StockCarta.objects.create(carta=carta, estado=estado, precio=precio)
            if stock:
                registrar_movimiento(stock_carta, ENTRADA, stock, self.admin)
        return carta

    def crear_producto(self, nombre, precio, stock, activo=True):
        producto = Producto.objects.create(nombre=nombre, categoria=self.sobres, precio=precio, activo=activo)
        if stock:
            registrar_movimiento(producto, ENTRADA, stock, self.admin)
        return producto


class CatalogoCartasTests(DatosCatalogo):
    def nombres(self, **filtros):
        respuesta = self.client.get(reverse("tienda:catalogo_cartas"), filtros)
        return [carta.nombre for carta in respuesta.context["pagina"]]

    def test_es_publico_y_solo_muestra_cartas_activas_con_stock(self):
        self.crear_carta("GD01-001", "Gundam", [("NM", 15000, 1)])
        self.crear_carta("GD01-012", "Zaku II", [("NM", 500, 0)])
        self.crear_carta("GD01-038", "Amuro Ray", [("NM", 3500, 2)], activo=False)
        respuesta = self.client.get(reverse("tienda:catalogo_cartas"))
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(self.nombres(), ["Gundam"])

    def test_precio_desde_es_el_estado_mas_barato_con_stock(self):
        self.crear_carta("GD01-001", "Gundam", [("NM", 15000, 1), ("LP", 12000, 1), ("MP", 9000, 0)])
        carta = self.client.get(reverse("tienda:catalogo_cartas")).context["pagina"][0]
        self.assertEqual((carta.precio_desde, carta.estados_disponibles, carta.stock_total), (12000, 2, 2))

    def test_busqueda_y_filtros(self):
        self.crear_carta("GD01-001", "Gundam", [("NM", 15000, 1)])
        self.crear_carta("GD01-041", "Char Aznable", [("NM", 4200, 1)], color=Carta.Color.ROJO)
        self.crear_carta("GD02-010", "Gundam Aerial", [("NM", 8000, 1)], expansion=self.gd02)
        self.assertEqual(sorted(self.nombres(q="gundam")), ["Gundam", "Gundam Aerial"])
        self.assertEqual(self.nombres(q="gd01-041"), ["Char Aznable"])
        self.assertEqual(self.nombres(color="ROJO"), ["Char Aznable"])
        self.assertEqual(self.nombres(expansion=self.gd02.pk), ["Gundam Aerial"])

    def test_orden_por_precio_y_orden_desconocido(self):
        self.crear_carta("GD01-001", "Gundam", [("NM", 15000, 1)])
        self.crear_carta("GD01-012", "Zaku II", [("NM", 500, 1)])
        self.assertEqual(self.nombres(orden="precio_menor"), ["Zaku II", "Gundam"])
        self.assertEqual(self.nombres(orden="precio_mayor"), ["Gundam", "Zaku II"])
        self.assertEqual(self.nombres(orden="cualquier-cosa"), ["Zaku II", "Gundam"])  # más nuevas primero


class FichaCartaTests(DatosCatalogo):
    def test_muestra_solo_estados_con_stock(self):
        carta = self.crear_carta("GD01-001", "Gundam", [("NM", 15000, 1), ("LP", 12000, 0)])
        respuesta = self.client.get(reverse("tienda:detalle_carta", args=[carta.pk]))
        self.assertEqual([e.estado for e in respuesta.context["estados"]], ["NM"])
        self.assertContains(respuesta, "$15.000")

    def test_carta_sin_stock_avisa(self):
        carta = self.crear_carta("GD01-012", "Zaku II", [("NM", 500, 0)])
        self.assertContains(self.client.get(reverse("tienda:detalle_carta", args=[carta.pk])), "Sin stock por ahora")

    def test_carta_inactiva_no_existe(self):
        carta = self.crear_carta("GD01-001", "Gundam", [("NM", 15000, 1)], activo=False)
        self.assertEqual(self.client.get(reverse("tienda:detalle_carta", args=[carta.pk])).status_code, 404)


class CatalogoSelladoTests(DatosCatalogo):
    def test_solo_productos_activos_con_stock_y_sin_inscripciones(self):
        self.crear_producto("Sobre GD01", 4990, 10)
        self.crear_producto("Sobre agotado", 4990, 0)
        self.crear_producto("Producto antiguo", 1000, 5, activo=False)
        torneo = crear_torneo(
            {"nombre": "Torneo semanal", "fecha_hora": timezone.now() + timedelta(days=3), "cupos": 8},
            precio=5000, usuario=self.admin,
        )
        respuesta = self.client.get(reverse("tienda:catalogo_sellado"))
        self.assertEqual([p.nombre for p in respuesta.context["pagina"]], ["Sobre GD01"])
        # El producto interno de inscripción tampoco tiene ficha pública
        url = reverse("tienda:detalle_producto", args=[torneo.producto_inscripcion.pk])
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_ficha_de_producto(self):
        sobre = self.crear_producto("Sobre GD01", 4990, 2)
        respuesta = self.client.get(reverse("tienda:detalle_producto", args=[sobre.pk]))
        self.assertContains(respuesta, "$4.990")
        self.assertContains(respuesta, "Últimas unidades")


class MenuTiendaTests(DatosCatalogo):
    def test_menu_marca_la_seccion_actual(self):
        respuesta = self.client.get(reverse("tienda:catalogo_sellado"))
        self.assertContains(respuesta, f'href="{reverse("tienda:catalogo_sellado")}" aria-current="page"')
        self.assertNotContains(respuesta, f'href="{reverse("tienda:catalogo_cartas")}" aria-current="page"')


# --- T2: carrito ---


class CarritoTests(DatosCatalogo):
    def setUp(self):
        super().setUp()
        self.cliente = Usuario.objects.create_user("cliente1", password="clave-segura-123", email_verificado=True)
        self.otro = Usuario.objects.create_user("cliente2", password="clave-segura-123", email_verificado=True)
        self.gundam = self.crear_carta("GD01-001", "Gundam", [("NM", 15000, 2), ("LP", 12000, 1)])
        self.nm = self.gundam.stocks.get(estado="NM")
        self.sobre = self.crear_producto("Sobre GD01", 4990, 10)
        self.client.force_login(self.cliente)
        abrir_caja()  # sin caja abierta no se vende en el local

    def agregar_carta(self, stock_carta, cantidad=1):
        return self.client.post(reverse("tienda:agregar_carta", args=[stock_carta.pk]), {"cantidad": cantidad})

    def test_agregar_suma_si_ya_estaba(self):
        self.agregar_carta(self.nm)
        self.agregar_carta(self.nm)
        self.assertEqual(ItemCarrito.objects.get(cliente=self.cliente).cantidad, 2)

    def test_no_se_agrega_mas_que_el_stock(self):
        self.agregar_carta(self.nm, 2)
        respuesta = self.agregar_carta(self.nm, 1)
        self.assertEqual(ItemCarrito.objects.get(cliente=self.cliente).cantidad, 2)
        mensajes = [str(m) for m in respuesta.wsgi_request._messages]
        self.assertIn("Solo quedan 2 unidades", mensajes[-1])

    def test_agregar_producto_y_resumen_con_iva(self):
        self.client.post(reverse("tienda:agregar_producto", args=[self.sobre.pk]), {"cantidad": 2})
        self.agregar_carta(self.nm)
        datos = carrito.resumen(self.cliente)
        self.assertEqual((datos["total"], datos["neto"], datos["iva"]), (24980, 20992, 3988))
        self.assertEqual(carrito.lineas_para_venta(self.cliente), [(self.sobre, 2), (self.nm, 1)])

    def test_cambiar_cantidad_y_cero_quita(self):
        self.agregar_carta(self.nm)
        linea = ItemCarrito.objects.get(cliente=self.cliente)
        url = reverse("tienda:cambiar_cantidad", args=[linea.pk])
        self.client.post(url, {"cantidad": 2})
        linea.refresh_from_db()
        self.assertEqual(linea.cantidad, 2)
        self.client.post(url, {"cantidad": 5})  # más que el stock: no cambia
        linea.refresh_from_db()
        self.assertEqual(linea.cantidad, 2)
        self.client.post(url, {"cantidad": 0})
        self.assertFalse(ItemCarrito.objects.exists())

    def test_cada_cliente_solo_toca_su_carrito(self):
        ajena = carrito.agregar(self.otro, self.nm, 1)
        for nombre in ("cambiar_cantidad", "quitar_del_carrito"):
            respuesta = self.client.post(reverse(f"tienda:{nombre}", args=[ajena.pk]), {"cantidad": 5})
            self.assertRedirects(respuesta, reverse("tienda:carrito"))  # no la encuentra en su carrito
        self.client.post(reverse("tienda:vaciar_carrito"))
        ajena.refresh_from_db()  # sigue intacta
        self.assertEqual(ajena.cantidad, 1)

    def test_no_se_agregan_cartas_inactivas_ni_inscripciones(self):
        self.gundam.activo = False
        self.gundam.save()
        self.assertRedirects(self.agregar_carta(self.nm), reverse("tienda:catalogo_cartas"))
        torneo = crear_torneo(
            {"nombre": "Torneo semanal", "fecha_hora": timezone.now() + timedelta(days=3), "cupos": 8},
            precio=5000, usuario=self.admin,
        )
        url = reverse("tienda:agregar_producto", args=[torneo.producto_inscripcion.pk])
        self.assertRedirects(self.client.post(url, {"cantidad": 1}), reverse("tienda:catalogo_sellado"))
        self.assertFalse(ItemCarrito.objects.exists())

    def test_avisa_si_el_stock_bajo_despues_de_agregar(self):
        self.agregar_carta(self.nm, 2)
        crear_venta([(self.nm, 1)], self.admin, canal=Venta.Canal.POS, medio_pago=Venta.MedioPago.EFECTIVO)
        respuesta = self.client.get(reverse("tienda:carrito"))
        self.assertTrue(respuesta.context["falta_stock"])
        self.assertContains(respuesta, "Solo quedan 1")

    def test_requiere_sesion_y_post(self):
        self.client.logout()
        self.assertEqual(self.client.get(reverse("tienda:carrito")).status_code, 302)
        self.assertEqual(self.agregar_carta(self.nm).status_code, 302)
        self.assertFalse(ItemCarrito.objects.exists())
        self.client.force_login(self.cliente)
        self.assertEqual(self.client.get(reverse("tienda:vaciar_carrito")).status_code, 405)

    def test_encabezado_muestra_unidades_y_ficha_pide_sesion_sin_cuenta(self):
        self.agregar_carta(self.nm, 2)
        ficha = reverse("tienda:detalle_carta", args=[self.gundam.pk])
        self.assertContains(self.client.get(ficha), 'class="contador-carrito" data-contador-carrito >2</span>')
        self.client.logout()
        respuesta = self.client.get(ficha)
        self.assertContains(respuesta, "Inicia sesión para comprar")
        self.assertNotContains(respuesta, reverse("tienda:agregar_carta", args=[self.nm.pk]))


    def test_botones_del_catalogo_sin_recargar_y_comprar_ahora(self):
        """Retroalimentación TW1: «Agregar» suma sin salir del catálogo y «Comprar ahora» lleva al carrito."""
        ajax = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest"}
        respuesta = self.client.post(reverse("tienda:agregar_carta", args=[self.nm.pk]), {"cantidad": 1}, **ajax)
        self.assertEqual(respuesta.json(), {"ok": True, "mensaje": "Agregado al carrito: GD01-001 Gundam · NM.",
                                            "cantidad_carrito": 1})
        respuesta = self.client.post(reverse("tienda:agregar_carta", args=[self.nm.pk]), {"cantidad": 5}, **ajax)
        self.assertFalse(respuesta.json()["ok"])  # no hay 6 unidades
        self.assertEqual(respuesta.json()["cantidad_carrito"], 1)

        respuesta = self.client.post(reverse("tienda:agregar_producto", args=[self.sobre.pk]),
                                     {"cantidad": 1, "comprar_ahora": "1"})
        self.assertRedirects(respuesta, reverse("tienda:carrito"))
        # Sin AJAX vuelve a la página de origen, solo si es de este sitio
        volver = reverse("tienda:catalogo_sellado") + "?pagina=2"
        respuesta = self.client.post(reverse("tienda:agregar_producto", args=[self.sobre.pk]),
                                     {"cantidad": 1, "siguiente": volver})
        self.assertRedirects(respuesta, volver, fetch_redirect_response=False)
        respuesta = self.client.post(reverse("tienda:agregar_producto", args=[self.sobre.pk]),
                                     {"cantidad": 1, "siguiente": "https://otro-sitio.example.com/"})
        self.assertNotIn("otro-sitio", respuesta["Location"])

    def test_tarjeta_del_catalogo_trae_los_tres_botones(self):
        respuesta = self.client.get(reverse("tienda:catalogo_cartas"))
        for texto in ("Agregar", "Agregar y pagar ahora", reverse("tienda:agregar_a_deseos", args=[self.gundam.pk])):
            self.assertContains(respuesta, texto)

# --- T3: pago con Webpay (Transbank se simula; las pruebas nunca se conectan) ---


def respuesta_commit(monto, aprobado=True):
    """Lo que devuelve Transbank al confirmar (solo los campos que usamos)."""
    return {
        "status": "AUTHORIZED" if aprobado else "FAILED",
        "response_code": 0 if aprobado else -1,
        "amount": monto,
        "authorization_code": "1213" if aprobado else "000000",
        "payment_type_code": "VD",
        "installments_number": 0,
        "card_detail": {"card_number": "6623"},
    }


class ConTransbankSimulado(DatosCatalogo):
    def setUp(self):
        super().setUp()
        self.cliente = Usuario.objects.create_user("cliente1", password="clave-segura-123", email_verificado=True)
        self.gundam = self.crear_carta("GD01-001", "Gundam", [("NM", 15000, 2)])
        self.nm = self.gundam.stocks.get(estado="NM")
        self.sobre = self.crear_producto("Sobre GD01", 5000, 10)
        self.client.force_login(self.cliente)

        # Transbank simulado
        parche = mock.patch("tienda.webpay._transaccion")
        self.transbank = parche.start().return_value
        self.addCleanup(parche.stop)
        self.transbank.create.return_value = {"token": "t" * 64, "url": "https://webpay3gint.transbank.cl/webpayserver/initTransaction"}

    def pagar_carrito(self):
        carrito.agregar(self.cliente, self.nm, 1)
        carrito.agregar(self.cliente, self.sobre, 2)
        respuesta = self.client.post(reverse("tienda:pagar"))
        return respuesta, PagoWebpay.objects.get()

    def volver(self, **datos):
        return self.client.post(reverse("tienda:retorno_webpay"), datos)


class WebpayTests(ConTransbankSimulado):
    def setUp(self):
        super().setUp()
        abrir_caja()  # sin caja abierta no se vende en el local

    def test_pagar_crea_venta_pendiente_y_envia_a_webpay(self):
        respuesta, pago = self.pagar_carrito()
        self.assertEqual((pago.venta.estado, pago.monto, pago.estado), (Venta.Estado.PENDIENTE, 25000, "INICIADO"))
        self.transbank.create.assert_called_once()
        self.assertContains(respuesta, 'name="token_ws" value="' + "t" * 64)
        self.assertContains(respuesta, "webpay3gint.transbank.cl")

    def test_pago_aprobado_descuenta_stock_y_vacia_el_carrito(self):
        _, pago = self.pagar_carrito()
        self.transbank.commit.return_value = respuesta_commit(25000)
        respuesta = self.volver(token_ws=pago.token)
        pago.refresh_from_db()
        self.nm.refresh_from_db()
        self.assertRedirects(respuesta, reverse("tienda:resultado_pago", args=[pago.pk]))
        self.assertEqual((pago.estado, pago.codigo_autorizacion, pago.ultimos_digitos), ("APROBADO", "1213", "6623"))
        self.assertEqual(pago.venta.estado, Venta.Estado.PAGADA)
        self.assertEqual(self.nm.stock, 1)
        self.assertFalse(ItemCarrito.objects.exists())
        self.assertContains(self.client.get(respuesta.url), "Pago aprobado")

    def test_pago_rechazado_anula_la_venta_y_conserva_el_carrito(self):
        _, pago = self.pagar_carrito()
        self.transbank.commit.return_value = respuesta_commit(25000, aprobado=False)
        self.volver(token_ws=pago.token)
        pago.refresh_from_db()
        self.nm.refresh_from_db()
        self.assertEqual((pago.estado, pago.venta.estado), ("RECHAZADO", Venta.Estado.ANULADA))
        self.assertFalse(pago.venta.requiere_reembolso)
        self.assertEqual(self.nm.stock, 2)
        self.assertEqual(ItemCarrito.objects.count(), 2)

    def test_cancelado_por_el_cliente_o_tiempo_agotado(self):
        _, pago = self.pagar_carrito()
        self.volver(TBK_TOKEN=pago.token, TBK_ORDEN_COMPRA=pago.orden_compra, TBK_ID_SESION="x")
        pago.refresh_from_db()
        self.assertEqual((pago.estado, pago.venta.estado), ("ANULADO", Venta.Estado.ANULADA))
        self.transbank.commit.assert_not_called()

        self.transbank.create.return_value = {"token": "u" * 64, "url": "https://webpay"}
        self.client.post(reverse("tienda:pagar"))
        segundo = PagoWebpay.objects.get(token="u" * 64)
        self.volver(TBK_ORDEN_COMPRA=segundo.orden_compra, TBK_ID_SESION="x")  # tiempo agotado
        segundo.refresh_from_db()
        self.assertEqual(segundo.estado, "ANULADO")

    def test_volver_dos_veces_no_confirma_dos_veces(self):
        _, pago = self.pagar_carrito()
        self.transbank.commit.return_value = respuesta_commit(25000)
        self.volver(token_ws=pago.token)
        self.volver(token_ws=pago.token)
        self.transbank.commit.assert_called_once()
        self.nm.refresh_from_db()
        self.assertEqual(self.nm.stock, 1)

    def test_si_se_agoto_el_stock_mientras_pagaba_queda_para_reembolso(self):
        _, pago = self.pagar_carrito()
        crear_venta([(self.nm, 2)], self.admin, canal=Venta.Canal.POS, medio_pago=Venta.MedioPago.EFECTIVO)
        self.transbank.commit.return_value = respuesta_commit(25000)
        respuesta = self.volver(token_ws=pago.token)
        pago.refresh_from_db()
        self.assertEqual(pago.estado, "APROBADO")
        self.assertEqual(pago.venta.estado, Venta.Estado.ANULADA)
        self.assertTrue(pago.venta.requiere_reembolso)
        self.assertContains(self.client.get(respuesta.url), "te devolveremos el dinero")

    def test_error_de_transbank_al_iniciar_o_confirmar(self):
        carrito.agregar(self.cliente, self.nm, 1)
        self.transbank.create.side_effect = TransbankError("sin conexión")
        respuesta = self.client.post(reverse("tienda:pagar"))
        self.assertRedirects(respuesta, reverse("tienda:carrito"))
        self.assertEqual(Venta.objects.get().estado, Venta.Estado.ANULADA)

        self.transbank.create.side_effect = None
        self.client.post(reverse("tienda:pagar"))
        pago = PagoWebpay.objects.get()
        self.transbank.commit.side_effect = TransbankError("sin conexión")
        self.volver(token_ws=pago.token)
        pago.refresh_from_db()
        self.assertEqual((pago.estado, pago.venta.estado), ("RECHAZADO", Venta.Estado.ANULADA))

    def test_pagos_abandonados_se_anulan_al_volver_a_pagar(self):
        _, pago = self.pagar_carrito()
        PagoWebpay.objects.filter(pk=pago.pk).update(fecha=timezone.now() - timedelta(minutes=30))
        self.transbank.create.return_value = {"token": "u" * 64, "url": "https://webpay"}
        self.client.post(reverse("tienda:pagar"))
        pago.refresh_from_db()
        self.assertEqual((pago.estado, pago.venta.estado), ("ANULADO", Venta.Estado.ANULADA))

    def test_no_se_paga_carrito_vacio_ni_con_falta_de_stock(self):
        self.assertRedirects(self.client.post(reverse("tienda:pagar")), reverse("tienda:carrito"))
        carrito.agregar(self.cliente, self.nm, 2)
        crear_venta([(self.nm, 1)], self.admin, canal=Venta.Canal.POS, medio_pago=Venta.MedioPago.EFECTIVO)
        self.client.post(reverse("tienda:pagar"))
        self.assertFalse(Venta.objects.filter(canal=Venta.Canal.WEB).exists())
        self.transbank.create.assert_not_called()

    def test_resultado_solo_lo_ve_el_dueno(self):
        _, pago = self.pagar_carrito()
        Usuario.objects.create_user("cliente2", password="clave-segura-123", email_verificado=True)
        self.client.login(username="cliente2", password="clave-segura-123")
        self.assertRedirects(self.client.get(reverse("tienda:resultado_pago", args=[pago.pk])), reverse("ventas:mis_compras"))

    def test_retorno_sin_datos_o_con_token_desconocido(self):
        self.assertRedirects(self.volver(), reverse("ventas:mis_compras"))  # con aviso, sin error
        self.assertRedirects(self.volver(token_ws="x" * 64), reverse("ventas:mis_compras"))


class InscripcionWebTests(ConTransbankSimulado):
    def setUp(self):
        super().setUp()
        self.torneo = crear_torneo(
            {"nombre": "Torneo semanal", "fecha_hora": timezone.now() + timedelta(days=3), "cupos": 8},
            precio=5000, usuario=self.admin,
        )

    def test_inscripcion_pagada_toma_cupo_y_no_toca_el_carrito(self):
        carrito.agregar(self.cliente, self.sobre, 1)
        self.client.post(reverse("tienda:inscribirse_torneo", args=[self.torneo.pk]))
        pago = PagoWebpay.objects.get()
        self.assertEqual((pago.origen, pago.monto), ("INSCRIPCION", 5000))
        self.transbank.commit.return_value = respuesta_commit(5000)
        respuesta = self.volver(token_ws=pago.token)
        self.torneo.refresh_from_db()
        self.assertEqual(self.torneo.cupos_disponibles, 7)
        self.assertTrue(self.torneo.inscripciones_pagadas().filter(jugador=self.cliente).exists())
        self.assertEqual(ItemCarrito.objects.count(), 1)
        self.assertContains(self.client.get(respuesta.url), "Quedaste inscrito")

    def test_ficha_del_torneo_muestra_el_boton(self):
        respuesta = self.client.get(reverse("torneos:detalle_torneo", args=[self.torneo.pk]))
        self.assertContains(respuesta, reverse("tienda:inscribirse_torneo", args=[self.torneo.pk]))
        self.client.logout()
        respuesta = self.client.get(reverse("torneos:detalle_torneo", args=[self.torneo.pk]))
        self.assertContains(respuesta, "Ingresar para inscribirme")


# --- Lista de deseos ---


class DeseosTests(DatosCatalogo):
    def setUp(self):
        super().setUp()
        self.cliente = Usuario.objects.create_user("cliente1", "cliente@correo.cl", "clave-segura-123", email_verificado=True)
        self.agotada = self.crear_carta("GD01-050", "Zeta", [("NM", 9000, 0)])
        self.nm = self.agotada.stocks.get()
        abrir_caja()  # sin caja abierta no se vende en el local

    def entrar(self, cantidad=1):
        with self.captureOnCommitCallbacks(execute=True):
            registrar_movimiento(self.nm, ENTRADA, cantidad, self.admin)

    def test_avisa_una_vez_cuando_llega_stock(self):
        deseo = agregar_deseo(self.cliente, self.agotada)
        self.assertTrue(deseo.esperando_stock)
        self.entrar()
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("Zeta", mail.outbox[0].subject)
        self.assertIn(reverse("tienda:detalle_carta", args=[self.agotada.pk]), mail.outbox[0].body)
        self.entrar()  # más stock: no se vuelve a avisar
        self.assertEqual(len(mail.outbox), 1)
        deseo.refresh_from_db()
        self.assertFalse(deseo.esperando_stock)
        self.assertIsNotNone(deseo.fecha_aviso)

    def test_si_se_agota_y_vuelve_avisa_otra_vez(self):
        agregar_deseo(self.cliente, self.agotada)
        self.entrar()
        crear_venta([(self.nm, 1)], self.admin, canal=Venta.Canal.POS, medio_pago=Venta.MedioPago.EFECTIVO)
        self.assertTrue(Deseo.objects.get().esperando_stock)
        self.entrar()
        self.assertEqual(len(mail.outbox), 2)

    def test_carta_con_stock_no_espera_ni_avisa(self):
        con_stock = self.crear_carta("GD01-051", "Nu", [("NM", 5000, 2)])
        self.assertFalse(agregar_deseo(self.cliente, con_stock).esperando_stock)
        with self.captureOnCommitCallbacks(execute=True):
            registrar_movimiento(con_stock.stocks.get(), ENTRADA, 1, self.admin)
        self.assertEqual(len(mail.outbox), 0)

    def test_cambio_de_precio_no_avisa(self):
        agregar_deseo(self.cliente, self.agotada)
        with self.captureOnCommitCallbacks(execute=True):
            cambiar_precio(self.nm, 9500, self.admin)
        self.assertEqual(len(mail.outbox), 0)
        self.assertTrue(Deseo.objects.get().esperando_stock)

    def test_vistas_agregar_listar_quitar(self):
        self.client.force_login(self.cliente)
        url = reverse("tienda:detalle_carta", args=[self.agotada.pk])
        self.assertContains(self.client.get(url), "Avísame cuando llegue")
        self.client.post(reverse("tienda:agregar_a_deseos", args=[self.agotada.pk]))
        self.client.post(reverse("tienda:agregar_a_deseos", args=[self.agotada.pk]))  # no se duplica
        self.assertEqual(Deseo.objects.filter(cliente=self.cliente).count(), 1)
        self.assertContains(self.client.get(reverse("tienda:mis_deseos")), "te avisaremos")

        self.entrar()
        respuesta = self.client.get(reverse("tienda:mis_deseos"))
        self.assertContains(respuesta, "Disponible")
        self.assertContains(respuesta, "1 llegó")  # aviso en el menú

        self.client.post(reverse("tienda:quitar_de_deseos", args=[self.agotada.pk]), {"volver": "lista"})
        self.assertFalse(Deseo.objects.exists())

    def test_cada_cliente_ve_solo_su_lista_y_anonimo_va_al_login(self):
        otro = Usuario.objects.create_user("cliente2", password="clave-segura-123", email_verificado=True)
        agregar_deseo(otro, self.agotada)
        self.client.force_login(self.cliente)
        self.assertNotContains(self.client.get(reverse("tienda:mis_deseos")), "Zeta")
        self.client.logout()
        self.assertEqual(self.client.get(reverse("tienda:mis_deseos")).status_code, 302)
        self.assertEqual(self.client.get(reverse("tienda:agregar_a_deseos", args=[self.agotada.pk])).status_code, 302)

    def test_catalogo_puede_mostrar_agotadas(self):
        url = reverse("tienda:catalogo_cartas")
        self.assertNotContains(self.client.get(url), "Zeta")
        respuesta = self.client.get(url, {"agotadas": "1"})
        self.assertContains(respuesta, "Zeta")
        self.assertContains(respuesta, "Agotada")


# --- Venta pausada ---


class VentaPausadaTests(DatosCatalogo):
    def setUp(self):
        super().setUp()
        self.cliente = Usuario.objects.create_user("cliente1", "cliente@correo.cl", "clave-segura-123", email_verificado=True)
        self.carta = self.crear_carta("GD01-060", "Sazabi", [("NM", 20000, 2)])
        self.nm = self.carta.stocks.get()

    def test_no_aparece_en_la_tienda(self):
        carrito.agregar(self.cliente, self.nm, 1)  # estaba en el carrito antes de pausar
        self.carta.pausar_venta(self.admin)
        self.assertNotContains(self.client.get(reverse("tienda:catalogo_cartas")), "Sazabi")
        self.assertNotContains(self.client.get(reverse("tienda:catalogo_cartas"), {"agotadas": "1"}), "Sazabi")
        self.assertContains(self.client.get(reverse("tienda:detalle_carta", args=[self.carta.pk])), "no está a la venta")
        self.assertTrue(carrito.resumen(self.cliente)["falta_stock"])  # no se puede pagar
        self.assertFalse(carrito.cartas_vendibles().filter(pk=self.nm.pk).exists())

    def test_lista_de_deseos_espera_y_avisa_al_reanudar(self):
        deseo = agregar_deseo(self.cliente, self.carta)
        self.assertFalse(deseo.esperando_stock)
        with self.captureOnCommitCallbacks(execute=True):
            self.carta.pausar_venta(self.admin)
        deseo.refresh_from_db()
        self.assertTrue(deseo.esperando_stock)
        with self.captureOnCommitCallbacks(execute=True):
            registrar_movimiento(self.nm, ENTRADA, 1, self.admin)  # entra stock pero sigue pausada
        self.assertEqual(len(mail.outbox), 0)
        with self.captureOnCommitCallbacks(execute=True):
            self.carta.reanudar_venta()
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("Sazabi", mail.outbox[0].subject)
