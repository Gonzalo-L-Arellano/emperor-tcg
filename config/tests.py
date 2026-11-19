from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from cuentas.models import Usuario
from inventario.models import Carta, Expansion, MovimientoStock, StockCarta
from inventario.stock import registrar_movimiento
from torneos.models import Torneo
from torneos.servicios import crear_torneo, suspender_torneo

CLAVE = "clave-segura-123"
ENTRADA = MovimientoStock.Tipo.ENTRADA


class InicioTests(TestCase):
    def setUp(self):
        self.admin = Usuario.objects.create_user("admin1", password=CLAVE, rol=Usuario.Rol.ADMINISTRADOR)
        self.expansion = Expansion.objects.create(codigo="GD01", nombre="Newtype Rising")

    def crear_carta(self, codigo, nombre, estados, activo=True):
        """`estados`: lista de (estado, precio, stock)."""
        carta = Carta.objects.create(
            codigo=codigo, nombre=nombre, expansion=self.expansion,
            rareza=Carta.Rareza.RARA, tipo=Carta.Tipo.UNIDAD, activo=activo,
        )
        stocks = []
        for estado, precio, stock in estados:
            stock_carta = StockCarta.objects.create(carta=carta, estado=estado, precio=precio)
            if stock:
                registrar_movimiento(stock_carta, ENTRADA, stock, self.admin)
            stocks.append(stock_carta)
        return carta, stocks

    def crear_torneo(self, nombre, dias):
        return crear_torneo(
            {"nombre": nombre, "fecha_hora": timezone.now() + timedelta(days=dias), "cupos": 8},
            precio=5000, usuario=self.admin,
        )

    def test_responde_sin_iniciar_sesion(self):
        respuesta = self.client.get(reverse("inicio"))
        self.assertEqual(respuesta.status_code, 200)
        self.assertTemplateUsed(respuesta, "inicio.html")

    def test_muestra_cartas_con_stock_y_precio_desde_el_mas_barato(self):
        _, (nm, lp) = self.crear_carta("GD01-001", "Gundam", [("NM", 15000, 1), ("LP", 12000, 2)])
        respuesta = self.client.get(reverse("inicio"))
        carta = respuesta.context["cartas"][0]
        self.assertEqual((carta.precio_desde, carta.stock_total, carta.estados_disponibles), (12000, 3, 2))
        self.assertEqual(carta.stock_mas_barato, lp.pk)
        self.assertContains(respuesta, reverse("inventario:precio_publico", args=[lp.pk]))
        self.assertContains(respuesta, "$12.000")

    def test_estado_sin_stock_no_cuenta_para_el_precio(self):
        _, (nm, lp) = self.crear_carta("GD01-001", "Gundam", [("NM", 15000, 1), ("LP", 12000, 0)])
        carta = self.client.get(reverse("inicio")).context["cartas"][0]
        self.assertEqual((carta.precio_desde, carta.stock_mas_barato, carta.estados_disponibles), (15000, nm.pk, 1))

    def test_oculta_cartas_sin_stock_o_inactivas(self):
        self.crear_carta("GD01-001", "Gundam", [("NM", 15000, 1)])
        self.crear_carta("GD01-012", "Zaku II", [("NM", 500, 0)])
        self.crear_carta("GD01-038", "Amuro Ray", [("NM", 3500, 2)], activo=False)
        cartas = list(self.client.get(reverse("inicio")).context["cartas"])
        self.assertEqual([c.nombre for c in cartas], ["Gundam"])

    def test_muestra_proximos_torneos_sin_suspendidos_ni_pasados(self):
        proximo = self.crear_torneo("Torneo semanal", dias=3)
        suspendido = self.crear_torneo("Torneo suspendido", dias=5)
        suspender_torneo(suspendido, self.admin, "Lluvia")
        pasado = self.crear_torneo("Torneo pasado", dias=3)
        Torneo.objects.filter(pk=pasado.pk).update(fecha_hora=timezone.now() - timedelta(days=1))

        respuesta = self.client.get(reverse("inicio"))
        self.assertEqual(list(respuesta.context["torneos"]), [proximo])
        self.assertContains(respuesta, reverse("torneos:detalle_torneo", args=[proximo.pk]))

    def test_sin_datos_muestra_mensajes_vacios(self):
        respuesta = self.client.get(reverse("inicio"))
        self.assertContains(respuesta, "Pronto publicaremos las cartas")
        self.assertContains(respuesta, "Aún no hay torneos programados")


class MenuTests(TestCase):
    """El menú de gestión solo aparece al personal (los permisos reales están en cada vista)."""

    def test_vendedor_ve_menu_de_gestion(self):
        Usuario.objects.create_user("vendedor1", password=CLAVE, rol=Usuario.Rol.VENDEDOR)
        self.client.login(username="vendedor1", password=CLAVE)
        respuesta = self.client.get(reverse("inicio"))
        self.assertContains(respuesta, 'aria-label="Gestión de la tienda"')
        self.assertContains(respuesta, reverse("ventas:pos"))
        self.assertNotContains(respuesta, reverse("cuentas:vendedores"))

    def test_cliente_y_anonimo_no_ven_menu_de_gestion(self):
        respuesta = self.client.get(reverse("inicio"))
        self.assertNotContains(respuesta, 'aria-label="Gestión de la tienda"')

        Usuario.objects.create_user("cliente1", password=CLAVE)
        self.client.login(username="cliente1", password=CLAVE)
        respuesta = self.client.get(reverse("inicio"))
        self.assertNotContains(respuesta, 'aria-label="Gestión de la tienda"')
        self.assertContains(respuesta, reverse("ventas:mis_compras"))
