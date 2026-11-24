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
        self.assertContains(interna, '<body class="gestion">')
        self.assertContains(interna, 'aria-label="Menú de gestión"')
        publica = self.client.get(reverse("tienda:catalogo_cartas"))
        self.assertNotContains(publica, '<body class="gestion">')
        self.assertContains(publica, reverse("gestion:inicio"))  # acceso al panel desde la tienda
        self.assertContains(self.client.get(reverse("cuentas:perfil")), '<body class="gestion">')

    def test_cliente_siempre_ve_la_tienda(self):
        self.client.force_login(self.cliente)
        self.assertNotContains(self.client.get(reverse("cuentas:perfil")), '<body class="gestion">')
        self.assertNotContains(self.client.get(reverse("ventas:mis_compras")), '<body class="gestion">')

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
    def test_resumen_del_dia(self):
        self.vender(cantidad=2)
        self.compra_web(self.cliente)
        anular_venta(self.vender(), self.admin, "error")
        self.client.force_login(self.admin)
        respuesta = self.client.get(reverse("gestion:inicio"))
        hoy = respuesta.context["hoy"]
        self.assertEqual((hoy["ventas_cantidad"], hoy["ventas_total"], hoy["ventas_web"]), (2, 18000, 1))
        self.assertEqual(hoy["por_preparar"], 1)
        self.assertEqual(hoy["efectivo_neto"], 8000)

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
        self.assertNotContains(respuesta, "reembolso")
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse("gestion:inicio")), "1 reembolso pendiente")


class ClientesTests(DatosGestion):
    def test_lista_con_totales_y_busqueda(self):
        self.vender(self.cliente, 2)
        anular_venta(self.vender(self.cliente), self.admin, "error")  # no cuenta
        self.client.force_login(self.vendedor)
        respuesta = self.client.get(reverse("gestion:clientes"))
        fila = next(c for c in respuesta.context["clientes"] if c.pk == self.cliente.pk)
        self.assertEqual((fila.cantidad_compras, fila.total_comprado), (1, 8000))
        self.assertNotIn(self.vendedor, list(respuesta.context["clientes"]))  # solo clientes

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

    def test_ficha_solo_de_clientes(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse("gestion:detalle_cliente", args=[self.vendedor.pk])).status_code, 404)


class BuscarTests(DatosGestion):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.vendedor)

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
