from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from cuentas.models import Usuario
from inventario.models import Carta, Categoria, Expansion, MovimientoStock, Producto, StockCarta
from inventario.stock import registrar_movimiento
from torneos.servicios import crear_torneo
from ventas.models import Venta
from ventas.servicios import crear_venta

from . import carrito
from .models import ItemCarrito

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
        self.cliente = Usuario.objects.create_user("cliente1", password="clave-segura-123")
        self.otro = Usuario.objects.create_user("cliente2", password="clave-segura-123")
        self.gundam = self.crear_carta("GD01-001", "Gundam", [("NM", 15000, 2), ("LP", 12000, 1)])
        self.nm = self.gundam.stocks.get(estado="NM")
        self.sobre = self.crear_producto("Sobre GD01", 4990, 10)
        self.client.force_login(self.cliente)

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
            respuesta = self.client.post(reverse(f"tienda:{nombre}", args=[ajena.pk]), {"cantidad": 0})
            self.assertEqual(respuesta.status_code, 404)
        self.client.post(reverse("tienda:vaciar_carrito"))
        self.assertTrue(ItemCarrito.objects.filter(pk=ajena.pk).exists())

    def test_no_se_agregan_cartas_inactivas_ni_inscripciones(self):
        self.gundam.activo = False
        self.gundam.save()
        self.assertEqual(self.agregar_carta(self.nm).status_code, 404)
        torneo = crear_torneo(
            {"nombre": "Torneo semanal", "fecha_hora": timezone.now() + timedelta(days=3), "cupos": 8},
            precio=5000, usuario=self.admin,
        )
        url = reverse("tienda:agregar_producto", args=[torneo.producto_inscripcion.pk])
        self.assertEqual(self.client.post(url, {"cantidad": 1}).status_code, 404)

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
        self.assertContains(self.client.get(ficha), "Carrito (2)")
        self.client.logout()
        respuesta = self.client.get(ficha)
        self.assertContains(respuesta, "Inicia sesión para comprar")
        self.assertNotContains(respuesta, reverse("tienda:agregar_carta", args=[self.nm.pk]))
