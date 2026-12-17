import re
from datetime import timedelta

from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from compras.models import CartaBuscada, Cita, ItemCita
from compras.servicios import registrar_compra
from cuentas.models import Usuario
from inventario.models import Carta, Categoria, Expansion, MovimientoStock, Producto, StockCarta
from inventario.stock import registrar_movimiento
from ventas.models import Venta
from ventas.servicios import anular_venta, confirmar_pago, crear_venta, crear_venta_pendiente
from config.pruebas import abrir_caja

CLAVE = "clave-segura-123"
EFECTIVO = Venta.MedioPago.EFECTIVO


class DatosGestion(TestCase):
    def setUp(self):
        self.admin = Usuario.objects.create_user("admin1", password=CLAVE, rol=Usuario.Rol.ADMINISTRADOR)
        self.vendedor = Usuario.objects.create_user("vendedor1", password=CLAVE, rol=Usuario.Rol.VENDEDOR)
        self.cliente = Usuario.objects.create_user(
            "cliente1", "diego@correo.cl", CLAVE, first_name="Diego", last_name="Muñoz", telefono="+56911112222"
        )
        self.otro = Usuario.objects.create_user("cliente2", "camila@correo.cl", CLAVE, first_name="Camila")
        expansion = Expansion.objects.create(codigo="GD01", nombre="Newtype Rising")
        self.sobre = Producto.objects.create(
            nombre="Sobre GD01", categoria=Categoria.objects.create(nombre="Sobres"), expansion=expansion, precio=4000
        )
        registrar_movimiento(self.sobre, MovimientoStock.Tipo.ENTRADA, 20, self.admin)
        self.carta = Carta.objects.create(
            codigo="GD01-001", nombre="Gundam", expansion=expansion, rareza=Carta.Rareza.RARA, tipo=Carta.Tipo.UNIDAD
        )
        self.nm = StockCarta.objects.create(carta=self.carta, estado="NM", precio=10000)
        registrar_movimiento(self.nm, MovimientoStock.Tipo.ENTRADA, 3, self.admin)

    def vender(self, cliente=None, cantidad=1):
        return crear_venta([(self.sobre, cantidad)], self.vendedor, canal=Venta.Canal.POS, medio_pago=EFECTIVO, cliente=cliente)

    def compra_web(self, cliente):
        venta = crear_venta_pendiente([(self.nm, 1)], cliente)
        confirmar_pago(venta)
        return venta


class DisenoYAccesoTests(DatosGestion):
    def test_paginas_internas_usan_el_panel_y_las_publicas_la_tienda(self):
        self.client.force_login(self.vendedor)
        interna = self.client.get(reverse("ventas:pos"))
        self.assertContains(interna, '<body class="gestion"')
        self.assertContains(interna, 'aria-label="Menú de gestión"')
        publica = self.client.get(reverse("tienda:catalogo_cartas"))
        self.assertNotContains(publica, '<body class="gestion"')
        self.assertContains(publica, reverse("gestion:inicio"))  # acceso al panel desde la tienda
        self.assertContains(self.client.get(reverse("cuentas:perfil")), '<body class="gestion"')

    def test_cliente_siempre_ve_la_tienda(self):
        self.client.force_login(self.cliente)
        self.assertNotContains(self.client.get(reverse("cuentas:perfil")), '<body class="gestion"')
        self.assertNotContains(self.client.get(reverse("ventas:mis_compras")), '<body class="gestion"')

    def test_login_lleva_al_personal_al_panel_y_al_cliente_a_la_tienda(self):
        url = reverse("cuentas:login")
        respuesta = self.client.post(url, {"username": "vendedor1", "password": CLAVE})
        self.assertRedirects(respuesta, reverse("gestion:inicio"))
        self.client.logout()
        respuesta = self.client.post(url, {"username": "cliente1", "password": CLAVE})
        self.assertRedirects(respuesta, reverse("inicio"))
        self.client.logout()
        respuesta = self.client.post(f"{url}?next={reverse('ventas:retiros')}", {"username": "admin1", "password": CLAVE})
        self.assertRedirects(respuesta, reverse("ventas:retiros"))  # si hay `next`, se respeta

    def test_solo_personal(self):
        urls = [reverse("gestion:inicio"), reverse("gestion:clientes"), reverse("gestion:torneos"),
                reverse("gestion:buscar") + "?q=gundam", reverse("gestion:detalle_cliente", args=[self.cliente.pk])]
        for url in urls:
            self.assertEqual(self.client.get(url).status_code, 302, url)
        self.client.force_login(self.cliente)
        for url in urls:
            self.assertEqual(self.client.get(url).status_code, 403, url)
        self.client.force_login(self.vendedor)
        for url in urls:
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_menu_segun_rol(self):
        solo_admin = [reverse("reportes:panel"), reverse("cuentas:vendedores"), reverse("ventas:reembolsos"),
                      reverse("compras:lista_buscadas"), reverse("inventario:lista_movimientos"), reverse("inventario:importar_cartas")]
        self.client.force_login(self.vendedor)
        respuesta = self.client.get(reverse("gestion:inicio"))
        for url in solo_admin + [reverse("inventario:seleccionar_qr")]:
            self.assertNotContains(respuesta, f'href="{url}"')
        self.assertContains(respuesta, f'href="{reverse("ventas:pos")}"')

        self.vendedor.user_permissions.add(Permission.objects.get(codename="imprimir_qr"))
        self.vendedor = Usuario.objects.get(pk=self.vendedor.pk)  # recarga los permisos
        self.client.force_login(self.vendedor)
        self.assertContains(self.client.get(reverse("gestion:inicio")), f'href="{reverse("inventario:seleccionar_qr")}"')

        self.client.force_login(self.admin)
        respuesta = self.client.get(reverse("gestion:inicio"))
        for url in solo_admin:
            self.assertContains(respuesta, f'href="{url}"')

    def test_aviso_de_retiros_en_el_menu(self):
        self.compra_web(self.cliente)
        self.client.force_login(self.vendedor)
        self.assertContains(self.client.get(reverse("gestion:inicio")), '<span class="gestion-aviso" title="Pedidos por preparar">1</span>', html=True)


class InicioTests(DatosGestion):
    def setUp(self):
        super().setUp()
        abrir_caja()  # sin caja abierta no se vende en el local

    def test_resumen_del_dia(self):
        self.vender(cantidad=2)
        self.compra_web(self.cliente)
        anular_venta(self.vender(), self.admin, "error")
        self.client.force_login(self.admin)
        respuesta = self.client.get(reverse("gestion:inicio"))
        hoy = respuesta.context["hoy"]
        self.assertEqual((hoy["ventas_cantidad"], hoy["ventas_total"], hoy["ventas_web"]), (2, 18000, 1))
        self.assertEqual(hoy["por_preparar"], 1)
        # La venta anulada sigue en la caja hasta que se registre la devolución del dinero (en «Reembolsos»)
        self.assertEqual(hoy["efectivo_neto"], 12000)

    def test_visitas_de_hoy_y_reembolsos_solo_admin(self):
        buscada = CartaBuscada.objects.create(
            carta=self.carta, cantidad=2, porcentaje=70, vigente_hasta=timezone.now() + timedelta(days=3), creada_por=self.admin
        )
        cita = Cita.objects.create(cliente=self.cliente, fecha_hora=timezone.localtime().replace(hour=23, minute=30))
        ItemCita.objects.create(cita=cita, carta_buscada=buscada, cantidad=1)
        venta = self.compra_web(self.otro)
        anular_venta(venta, self.admin, "sin stock")  # queda con reembolso pendiente

        self.client.force_login(self.vendedor)
        respuesta = self.client.get(reverse("gestion:inicio"))
        self.assertContains(respuesta, "Visita de Diego Muñoz")
        self.assertNotContains(respuesta, "devolución de dinero pendiente")
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse("gestion:inicio")), "1 devolución de dinero pendiente")


class ClientesTests(DatosGestion):
    def setUp(self):
        super().setUp()
        abrir_caja()  # sin caja abierta no se vende en el local

    def test_lista_con_totales_y_busqueda(self):
        self.vender(self.cliente, 2)
        anular_venta(self.vender(self.cliente), self.admin, "error")  # no cuenta
        self.client.force_login(self.vendedor)
        respuesta = self.client.get(reverse("gestion:clientes"))
        fila = next(c for c in respuesta.context["pagina"] if c.pk == self.cliente.pk)
        self.assertEqual((fila.cantidad_compras, fila.total_comprado), (1, 8000))
        self.assertNotIn(self.vendedor, list(respuesta.context["pagina"]))  # solo clientes

        for texto in ["muñoz", "diego@", "1111"]:
            respuesta = self.client.get(reverse("gestion:clientes"), {"q": texto})
            self.assertContains(respuesta, "cliente1")
            self.assertNotContains(respuesta, "cliente2")

    def test_ficha_del_cliente(self):
        venta = self.compra_web(self.cliente)
        buscada = CartaBuscada.objects.create(
            carta=self.carta, cantidad=2, porcentaje=70, vigente_hasta=timezone.now() + timedelta(days=3), creada_por=self.admin
        )
        cita = Cita.objects.create(cliente=self.cliente, fecha_hora=timezone.now() + timedelta(hours=2))
        item = ItemCita.objects.create(cita=cita, carta_buscada=buscada, cantidad=1)
        compra = registrar_compra(cita, [(item, 1, "NM", 6000, None)], "TRANSFERENCIA", self.vendedor)
        self.client.force_login(self.vendedor)
        respuesta = self.client.get(reverse("gestion:detalle_cliente", args=[self.cliente.pk]))
        self.assertContains(respuesta, venta.folio)
        self.assertContains(respuesta, "En preparación")
        self.assertContains(respuesta, compra.folio)
        self.assertContains(respuesta, "+56911112222")
        # En las tablas no hay enlaces de texto: cada acción es un botón con su nombre
        tablas = respuesta.content.decode()[respuesta.content.decode().index("<h2>Compras</h2>"):]
        self.assertFalse(re.findall(r'<a (?![^>]*class="boton)', tablas))
        for boton in ("Ver comprobante", "Ver compra"):
            self.assertContains(respuesta, boton)

    def test_ficha_solo_de_clientes(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse("gestion:detalle_cliente", args=[self.vendedor.pk])).status_code, 404)


class BuscarTests(DatosGestion):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.vendedor)
        abrir_caja()  # sin caja abierta no se vende en el local

    def buscar(self, texto):
        return self.client.get(reverse("gestion:buscar"), {"q": texto})

    def test_folio_exacto_abre_la_ficha(self):
        venta = self.vender()
        self.assertRedirects(self.buscar(venta.folio), reverse("ventas:detalle_venta", args=[venta.pk]))
        self.assertRedirects(self.buscar(f"v-{venta.pk}"), reverse("ventas:detalle_venta", args=[venta.pk]))

    def test_texto_busca_en_cartas_productos_y_clientes(self):
        respuesta = self.buscar("gd01")
        self.assertContains(respuesta, "GD01-001")
        self.assertContains(respuesta, "Sobre GD01")
        respuesta = self.buscar("camila")
        self.assertContains(respuesta, "cliente2")
        self.assertEqual(respuesta.context["busqueda_general"], "camila")

    def test_sin_resultados_y_folio_inexistente(self):
        self.assertContains(self.buscar("V-999999"), "No se encontró nada")
        self.assertRedirects(self.buscar(""), reverse("gestion:inicio"))


class SolicitudesTests(DatosGestion):
    """Retroalimentación 04-12: el vendedor pide correcciones y el administrador las aprueba o rechaza."""
    def setUp(self):
        super().setUp()
        abrir_caja()  # sin caja abierta no se vende en el local


    def test_anulacion_pedida_por_el_vendedor_y_aprobada(self):
        from gestion.models import Solicitud
        venta = self.vender()
        self.client.force_login(self.vendedor)
        url = reverse("gestion:solicitar_anulacion", args=[venta.pk])
        self.client.post(url, {"motivo": "Se cobró dos veces"})
        self.client.post(url, {"motivo": "Otra vez"})  # una sola pendiente por venta
        solicitud = Solicitud.objects.get()
        self.assertEqual((solicitud.tipo, solicitud.solicitante), (Solicitud.Tipo.ANULAR_VENTA, self.vendedor))
        venta.refresh_from_db()
        self.assertEqual(venta.estado, Venta.Estado.PAGADA)  # hasta que el admin apruebe
        self.assertContains(self.client.get(reverse("ventas:detalle_venta", args=[venta.pk])), "ya fue solicitada")
        # El vendedor no puede resolver
        self.assertEqual(self.client.post(reverse("gestion:resolver_solicitud", args=[solicitud.pk]), {"accion": "aprobar"}).status_code, 403)
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse("gestion:inicio")), 'title="Solicitudes por revisar">1<')
        self.client.post(reverse("gestion:resolver_solicitud", args=[solicitud.pk]), {"accion": "aprobar", "comentario": "Ok"})
        venta.refresh_from_db()
        solicitud.refresh_from_db()
        self.assertEqual((venta.estado, venta.anulada_por), (Venta.Estado.ANULADA, self.admin))
        self.assertIn(solicitud.folio, venta.motivo_anulacion)
        self.assertEqual((solicitud.estado, solicitud.revisada_por), (Solicitud.Estado.APROBADA, self.admin))

    def test_correccion_de_movimiento_registra_la_diferencia(self):
        from gestion.models import Solicitud
        mal = registrar_movimiento(self.sobre, MovimientoStock.Tipo.ENTRADA, 10, self.vendedor, "Llegó caja")
        self.client.force_login(self.vendedor)
        self.assertContains(self.client.get(reverse("inventario:movimiento_producto", args=[self.sobre.pk])), "Pedir corrección")
        url = reverse("gestion:solicitar_correccion", args=[mal.pk])
        self.assertContains(self.client.post(url, {"cantidad_correcta": 10, "motivo": "Error"}), "igual a la registrada")
        self.client.post(url, {"cantidad_correcta": 1, "motivo": "Eran 1, no 10"})
        solicitud = Solicitud.objects.get()
        self.client.force_login(self.admin)
        self.client.post(reverse("gestion:resolver_solicitud", args=[solicitud.pk]), {"accion": "aprobar"})
        self.sobre.refresh_from_db()
        self.assertEqual(self.sobre.stock, 21)  # 20 + 10 - 9
        correccion = Solicitud.objects.get().movimiento_correccion
        self.assertEqual((correccion.tipo, correccion.cantidad, correccion.referencia),
                         (MovimientoStock.Tipo.SALIDA, -9, solicitud.folio))
        mal.refresh_from_db()
        self.assertEqual(mal.cantidad, 10)  # el original no se edita

    def test_solo_movimientos_propios_y_recientes(self):
        ajeno = registrar_movimiento(self.sobre, MovimientoStock.Tipo.ENTRADA, 2, self.admin, "Del admin")
        antiguo = registrar_movimiento(self.sobre, MovimientoStock.Tipo.SALIDA, 1, self.vendedor, "Roto", causa="MERMA")
        MovimientoStock.objects.filter(pk=antiguo.pk).update(fecha=timezone.now() - timedelta(days=8))
        self.client.force_login(self.vendedor)
        for movimiento in (ajeno, antiguo):
            respuesta = self.client.get(reverse("gestion:solicitar_correccion", args=[movimiento.pk]), follow=True)
            self.assertContains(respuesta, "no se puede corregir")

    def test_cambio_de_nombre_del_vendedor_pasa_por_aprobacion(self):
        from gestion.models import Solicitud
        self.vendedor.first_name, self.vendedor.last_name, self.vendedor.apellido_materno = "Vale", "Rojas", "Muñoz"
        self.vendedor.email = "vendedor1@correo.cl"
        self.vendedor.save()
        self.client.force_login(self.vendedor)
        datos = {"first_name": "Valentina", "last_name": "Rojas", "apellido_materno": "Muñoz",
                 "email": "nuevo@correo.cl", "telefono": ""}
        respuesta = self.client.post(reverse("cuentas:editar_perfil"), datos)
        self.assertContains(respuesta, "Explica por qué cambias tu nombre")
        self.client.post(reverse("cuentas:editar_perfil"), {**datos, "motivo_cambio": "Nombre completo"})
        self.vendedor.refresh_from_db()
        self.assertEqual((self.vendedor.first_name, self.vendedor.email), ("Vale", "nuevo@correo.cl"))
        solicitud = Solicitud.objects.get()
        self.client.force_login(self.admin)
        self.client.post(reverse("gestion:resolver_solicitud", args=[solicitud.pk]), {"accion": "rechazar"})
        self.assertEqual(Solicitud.objects.get().estado, Solicitud.Estado.PENDIENTE)  # rechazar exige comentario
        self.client.post(reverse("gestion:resolver_solicitud", args=[solicitud.pk]), {"accion": "aprobar"})
        self.vendedor.refresh_from_db()
        self.assertEqual(self.vendedor.get_full_name(), "Valentina Rojas Muñoz")
        self.client.force_login(self.vendedor)
        self.assertContains(self.client.get(reverse("gestion:mis_solicitudes")), "Aprobada")
