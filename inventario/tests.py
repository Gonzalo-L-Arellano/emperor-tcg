from datetime import timedelta
from io import BytesIO
from unittest import mock

from django.contrib.auth.models import Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from openpyxl import Workbook, load_workbook
from PIL import Image

from cuentas.models import Usuario

from .forms import CartaForm, ProductoForm
from .importacion import ErrorImportacion, importar_cartas, importar_productos
from .models import (
    CATEGORIA_INSCRIPCIONES, Apertura, Carta, Categoria, Expansion, HistorialPrecio, MovimientoStock, Producto,
    Recepcion, StockCarta,
)
from .qr import url_publica
from .stock import StockInsuficiente, ajustar_stock, cambiar_precio, registrar_movimiento
from .templatetags.precios import pesos
from config.excel import FILA_ENCABEZADO
from config.pruebas import abrir_caja

Tipo = MovimientoStock.Tipo
CLAVE = "clave-segura-123"


class DatosBase(TestCase):
    """Datos comunes para todas las pruebas de inventario."""

    def setUp(self):
        self.admin = Usuario.objects.create_user("admin1", password=CLAVE, rol=Usuario.Rol.ADMINISTRADOR)
        self.vendedor = Usuario.objects.create_user("vendedor1", password=CLAVE, rol=Usuario.Rol.VENDEDOR)
        self.cliente = Usuario.objects.create_user("cliente1", password=CLAVE)

        self.expansion = Expansion.objects.create(codigo="GD01", nombre="Newtype Rising")
        self.categoria = Categoria.objects.create(nombre="Booster Box")
        self.producto = Producto.objects.create(
            nombre="Booster Box GD01", categoria=self.categoria, expansion=self.expansion, precio=89990
        )
        self.carta = Carta.objects.create(
            codigo="GD01-001", nombre="Gundam", expansion=self.expansion,
            rareza=Carta.Rareza.LEGEND_RARE, tipo=Carta.Tipo.UNIDAD, color=Carta.Color.AZUL,
        )
        self.stock_nm = StockCarta.objects.create(carta=self.carta, estado=StockCarta.Estado.NM, precio=15000)


# --- Modelos ---


class ModelosTests(DatosBase):
    def test_sku_se_genera_con_el_id(self):
        self.assertEqual(self.producto.sku, f"ET-{self.producto.pk:04d}")
        otro = Producto.objects.create(nombre="Starter", categoria=self.categoria, precio=12990)
        self.assertNotEqual(otro.sku, self.producto.sku)

    def test_sku_no_cambia_al_editar(self):
        sku = self.producto.sku
        self.producto.nombre = "Otro nombre"
        self.producto.save()
        self.producto.refresh_from_db()
        self.assertEqual(self.producto.sku, sku)

    def test_estado_stock(self):
        self.producto.stock = 1
        self.assertEqual(self.producto.estado_stock, "CRITICO")
        self.producto.stock = 4
        self.assertEqual(self.producto.estado_stock, "BAJO")
        self.producto.stock = 10
        self.assertEqual(self.producto.estado_stock, "OK")

    def test_critico_no_puede_superar_minimo(self):
        with self.assertRaises(IntegrityError):
            Producto.objects.create(
                nombre="Malo", categoria=self.categoria, precio=1000, stock_minimo=2, stock_critico=5
            )

    def test_carta_alternativa_puede_compartir_codigo(self):
        Carta.objects.create(
            codigo="GD01-001", variante=Carta.Variante.PLUS, nombre="Gundam", expansion=self.expansion,
            rareza=Carta.Rareza.LEGEND_RARE, tipo=Carta.Tipo.UNIDAD,
        )
        self.assertEqual(Carta.objects.filter(codigo="GD01-001").count(), 2)

    def test_misma_carta_y_variante_no_se_repite(self):
        with self.assertRaises(IntegrityError):
            Carta.objects.create(
                codigo="GD01-001", nombre="Duplicada", expansion=self.expansion,
                rareza=Carta.Rareza.COMUN, tipo=Carta.Tipo.UNIDAD,
            )

    def test_stock_carta_unico_por_estado(self):
        StockCarta.objects.create(carta=self.carta, estado=StockCarta.Estado.LP, precio=9000)
        with self.assertRaises(IntegrityError):
            StockCarta.objects.create(carta=self.carta, estado=StockCarta.Estado.LP, precio=1)

    def test_movimiento_debe_apuntar_a_exactamente_un_item(self):
        datos = dict(tipo=Tipo.ENTRADA, cantidad=1, stock_anterior=0, stock_nuevo=1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            MovimientoStock.objects.create(**datos)
        with self.assertRaises(IntegrityError), transaction.atomic():
            MovimientoStock.objects.create(producto=self.producto, stock_carta=self.stock_nm, **datos)


# --- Funciones de stock ---


class StockTests(DatosBase):
    def test_entrada_suma_y_registra_movimiento(self):
        movimiento = registrar_movimiento(self.stock_nm, Tipo.ENTRADA, 3, self.vendedor, "Compra")
        self.stock_nm.refresh_from_db()
        self.assertEqual(self.stock_nm.stock, 3)
        self.assertEqual(
            (movimiento.cantidad, movimiento.stock_anterior, movimiento.stock_nuevo, movimiento.usuario),
            (3, 0, 3, self.vendedor),
        )
        self.assertEqual(movimiento.stock_carta, self.stock_nm)
        self.assertIsNone(movimiento.producto)

    def test_salida_resta_con_cantidad_negativa(self):
        registrar_movimiento(self.producto, Tipo.ENTRADA, 10, self.admin)
        movimiento = registrar_movimiento(self.producto, Tipo.VENTA, 4, self.admin, referencia="V-0001")
        self.producto.refresh_from_db()
        self.assertEqual(self.producto.stock, 6)
        self.assertEqual(movimiento.cantidad, -4)
        self.assertEqual(movimiento.referencia, "V-0001")

    def test_objeto_recibido_queda_actualizado(self):
        registrar_movimiento(self.producto, Tipo.ENTRADA, 5, self.admin)
        self.assertEqual(self.producto.stock, 5)

    def test_no_permite_stock_negativo(self):
        registrar_movimiento(self.producto, Tipo.ENTRADA, 2, self.admin)
        with self.assertRaises(StockInsuficiente):
            registrar_movimiento(self.producto, Tipo.SALIDA, 3, self.admin)
        self.producto.refresh_from_db()
        self.assertEqual(self.producto.stock, 2)
        self.assertEqual(self.producto.movimientos.count(), 1)

    def test_tipos_de_otros_modulos(self):
        registrar_movimiento(self.stock_nm, Tipo.COMPRA_CLIENTE, 2, self.admin)
        registrar_movimiento(self.stock_nm, Tipo.PREMIO_TORNEO, 1, self.admin)
        registrar_movimiento(self.producto, Tipo.ENTRADA, 1, self.admin)
        registrar_movimiento(self.producto, Tipo.APERTURA, 1, self.admin)
        self.stock_nm.refresh_from_db()
        self.producto.refresh_from_db()
        self.assertEqual((self.stock_nm.stock, self.producto.stock), (1, 0))

    def test_cantidad_debe_ser_positiva(self):
        with self.assertRaises(ValueError):
            registrar_movimiento(self.producto, Tipo.ENTRADA, 0, self.admin)

    def test_ajuste_no_se_usa_en_registrar_movimiento(self):
        with self.assertRaises(ValueError):
            registrar_movimiento(self.producto, Tipo.AJUSTE, 5, self.admin)

    def test_ajuste_deja_stock_real(self):
        registrar_movimiento(self.producto, Tipo.ENTRADA, 10, self.admin)
        movimiento = ajustar_stock(self.producto, 7, self.admin, "Conteo físico")
        self.producto.refresh_from_db()
        self.assertEqual(self.producto.stock, 7)
        self.assertEqual((movimiento.tipo, movimiento.cantidad), (Tipo.AJUSTE, -3))

    def test_ajuste_a_cero_y_sin_cambios(self):
        registrar_movimiento(self.producto, Tipo.ENTRADA, 3, self.admin)
        ajustar_stock(self.producto, 0, self.admin, "Perdida")
        self.assertIsNone(ajustar_stock(self.producto, 0, self.admin, "Sin cambio"))
        self.assertEqual(self.producto.movimientos.count(), 2)

    def test_ajuste_exige_motivo(self):
        with self.assertRaises(ValueError):
            ajustar_stock(self.producto, 3, self.admin, "")


class PrecioTests(DatosBase):
    def test_cambiar_precio_registra_historial(self):
        cambio = cambiar_precio(self.stock_nm, 18000, self.admin)
        self.stock_nm.refresh_from_db()
        self.assertEqual(self.stock_nm.precio, 18000)
        self.assertEqual((cambio.precio_anterior, cambio.precio_nuevo, cambio.usuario), (15000, 18000, self.admin))

    def test_mismo_precio_no_registra_historial(self):
        self.assertIsNone(cambiar_precio(self.stock_nm, 15000, self.admin))
        self.assertEqual(HistorialPrecio.objects.count(), 0)

    def test_precio_debe_ser_positivo(self):
        with self.assertRaises(ValueError):
            cambiar_precio(self.stock_nm, 0, self.admin)

    def test_filtro_pesos(self):
        self.assertEqual(pesos(1234567), "$1.234.567")
        self.assertEqual(pesos(990), "$990")


class HistorialPreciosTests(DatosBase):
    """Retroalimentación IN2 / RF-IN-10 y 11: precio y costo en el tiempo, gráfico y consulta del dueño."""

    def test_series_del_grafico(self):
        from . import precios

        registrar_movimiento(self.stock_nm, Tipo.ENTRADA, 2, self.admin, costo_unitario=10000)
        registrar_movimiento(self.stock_nm, Tipo.ENTRADA, 2, self.admin, costo_unitario=12000)
        cambiar_precio(self.stock_nm, 18000, self.admin)
        cambiar_precio(self.stock_nm, 16000, self.admin)
        self.stock_nm.refresh_from_db()

        serie = precios.serie_precio(self.stock_nm)
        self.assertEqual([valor for _, valor in serie], [15000, 18000, 16000, 16000])  # inicio, cambios y hoy
        self.assertEqual([valor for _, valor in precios.serie_costo(self.stock_nm)], [10000, 11000, 11000])
        publico = precios.datos_grafico(self.carta)["estados"][0]
        self.assertNotIn("costo", publico)  # el cliente nunca ve el costo
        self.assertIn("costo", precios.datos_grafico(self.carta, con_costo=True)["estados"][0])
        self.assertEqual([c.variacion for c in precios.ultimos_cambios(self.carta)], [-11, 20])
        self.assertEqual(precios.margen_bruto(11900, 7000), 30)  # sobre el neto ($10.000), como los reportes

    def test_ficha_muestra_costo_solo_al_dueno_y_cliente_ve_solo_precio(self):
        registrar_movimiento(self.stock_nm, Tipo.ENTRADA, 1, self.admin, costo_unitario=9000)
        cambiar_precio(self.stock_nm, 18000, self.admin)
        ficha = reverse("inventario:detalle_carta", args=[self.carta.pk])
        self.client.force_login(self.vendedor)
        self.assertNotIn("costo", self.client.get(ficha).context["datos_grafico"]["estados"][0])
        self.client.force_login(self.admin)
        self.assertIn("costo", self.client.get(ficha).context["datos_grafico"]["estados"][0])
        publica = self.client.get(reverse("tienda:detalle_carta", args=[self.carta.pk]))
        self.assertNotContains(publica, "9000")

    def test_historial_individual_de_la_carta(self):
        """Pedido del profesor: el historial de cada carta en su propia página, con un botón en cada carta."""
        otra = Carta.objects.create(codigo="GD01-002", nombre="Guncannon", expansion=self.expansion,
                                    rareza=Carta.Rareza.RARA, tipo=Carta.Tipo.UNIDAD)
        otra_nm = StockCarta.objects.create(carta=otra, estado="NM", precio=3000)
        lp = StockCarta.objects.create(carta=self.carta, estado="LP", precio=12000)
        cambiar_precio(self.stock_nm, 18000, self.admin)
        cambiar_precio(self.stock_nm, 16000, self.admin)
        cambiar_precio(otra_nm, 2500, self.admin)  # de otra carta: no debe aparecer
        url = reverse("inventario:historial_precios_carta", args=[self.carta.pk])

        self.client.force_login(self.vendedor)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertNotContains(self.client.get(reverse("inventario:lista_cartas")), url)

        self.client.force_login(self.admin)
        respuesta = self.client.get(url)
        self.assertEqual([c.precio_nuevo for c in respuesta.context["pagina"]], [16000, 18000])
        resumen = {fila["stock"].estado: fila for fila in respuesta.context["resumen"]}
        self.assertEqual((resumen["NM"]["inicial"], resumen["NM"]["cambios"], resumen["NM"]["variacion"]), (15000, 2, 7))
        self.assertEqual((resumen[lp.estado]["cambios"], resumen[lp.estado]["variacion"]), (0, None))
        self.assertIn("costo", respuesta.context["datos_grafico"]["estados"][0])
        self.assertEqual(len(self.client.get(url, {"estado": "LP"}).context["pagina"]), 0)
        self.assertEqual(len(self.client.get(url, {"direccion": "baja"}).context["pagina"]), 1)
        # Botón en la ficha y en cada fila de la lista
        self.assertContains(self.client.get(reverse("inventario:detalle_carta", args=[self.carta.pk])), url)
        self.assertContains(self.client.get(reverse("inventario:lista_cartas")), f'href="{url}" title="Historial de precios')
        libro = load_workbook(BytesIO(self.client.get(url, {"exportar": 1}).content))
        hoja = libro["Cambios de precio"]
        self.assertIn("GD01-001", hoja["A1"].value)
        filas = list(hoja.iter_rows(min_row=FILA_ENCABEZADO + 1, values_only=True))
        self.assertEqual([(f[2], f[3], f[4]) for f in filas], [(15000, 18000, 3000), (18000, 16000, -2000)])

    def test_historial_filtra_y_exporta_solo_el_dueno(self):
        otra = Carta.objects.create(codigo="GD01-002", nombre="Guncannon", expansion=self.expansion,
                                    rareza=Carta.Rareza.RARA, tipo=Carta.Tipo.UNIDAD)
        otra_nm = StockCarta.objects.create(carta=otra, estado="NM", precio=3000)
        cambiar_precio(self.stock_nm, 18000, self.admin)
        cambiar_precio(otra_nm, 2500, self.admin)
        url = reverse("inventario:historial_precios")
        self.client.force_login(self.vendedor)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.admin)
        self.assertEqual(len(self.client.get(url).context["pagina"]), 2)
        self.assertEqual([c.stock_carta for c in self.client.get(url, {"direccion": "baja"}).context["pagina"]], [otra_nm])
        self.assertEqual(len(self.client.get(url, {"busqueda": "gúncannon"}).context["pagina"]), 1)  # sin tildes
        libro = load_workbook(BytesIO(self.client.get(url, {"exportar": 1}).content))
        filas = list(libro["Cambios de precio"].iter_rows(min_row=FILA_ENCABEZADO + 1, values_only=True))
        self.assertEqual([(f[1], f[5], f[6]) for f in filas], [("GD01-001", 15000, 18000), ("GD01-002", 3000, 2500)])


# --- Vistas y permisos ---


class PermisosInventarioTests(DatosBase):
    def test_cliente_y_anonimo_no_entran(self):
        urls = [reverse("inventario:lista_productos"), reverse("inventario:lista_cartas")]
        for url in urls:
            self.assertEqual(self.client.get(url).status_code, 302)  # anónimo → login
        self.client.force_login(self.cliente)
        for url in urls:
            self.assertEqual(self.client.get(url).status_code, 403)

    def test_vendedor_ve_listados_pero_no_edita(self):
        self.client.force_login(self.vendedor)
        self.assertEqual(self.client.get(reverse("inventario:lista_productos")).status_code, 200)
        self.assertEqual(self.client.get(reverse("inventario:detalle_carta", args=[self.carta.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("inventario:editar_producto", args=[self.producto.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse("inventario:editar_carta", args=[self.carta.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse("inventario:lista_movimientos")).status_code, 403)

    def test_vendedor_no_cambia_precios(self):
        self.client.force_login(self.vendedor)
        respuesta = self.client.post(reverse("inventario:cambiar_precio_carta", args=[self.stock_nm.pk]), {"precio": 1})
        self.assertEqual(respuesta.status_code, 403)
        self.stock_nm.refresh_from_db()
        self.assertEqual(self.stock_nm.precio, 15000)

    def test_admin_cambia_precio(self):
        self.client.force_login(self.admin)
        self.client.post(reverse("inventario:cambiar_precio_carta", args=[self.stock_nm.pk]), {"precio": 20000})
        self.stock_nm.refresh_from_db()
        self.assertEqual(self.stock_nm.precio, 20000)
        self.assertEqual(HistorialPrecio.objects.count(), 1)

    def test_cambiar_precio_y_estado_solo_por_post(self):
        self.client.force_login(self.admin)
        self.assertEqual(
            self.client.get(reverse("inventario:cambiar_precio_carta", args=[self.stock_nm.pk])).status_code, 405
        )
        self.assertEqual(
            self.client.get(reverse("inventario:cambiar_estado_producto", args=[self.producto.pk])).status_code, 405
        )


class VistasInventarioTests(DatosBase):
    def test_crear_producto_con_stock_inicial_registra_movimiento(self):
        self.client.force_login(self.vendedor)
        respuesta = self.client.post(
            reverse("inventario:crear_producto"),
            {"nombre": "Starter ST01", "categoria": self.categoria.pk, "precio": 12990,
             "stock_minimo": 5, "stock_critico": 2, "stock_inicial": 6},
        )
        self.assertRedirects(respuesta, reverse("inventario:lista_productos"))
        producto = Producto.objects.get(nombre="Starter ST01")
        self.assertEqual(producto.stock, 6)
        self.assertEqual(producto.movimientos.get().motivo, "Stock inicial")

    def test_editar_producto_no_cambia_stock(self):
        registrar_movimiento(self.producto, Tipo.ENTRADA, 8, self.admin)
        self.client.force_login(self.admin)
        self.client.post(
            reverse("inventario:editar_producto", args=[self.producto.pk]),
            {"nombre": "Nuevo nombre", "categoria": self.categoria.pk, "precio": 95000,
             "stock_minimo": 5, "stock_critico": 2, "stock": 999},
        )
        self.producto.refresh_from_db()
        self.assertEqual((self.producto.nombre, self.producto.stock), ("Nuevo nombre", 8))

    def test_formulario_rechaza_critico_mayor_que_minimo(self):
        self.client.force_login(self.vendedor)
        respuesta = self.client.post(
            reverse("inventario:crear_producto"),
            {"nombre": "X", "categoria": self.categoria.pk, "precio": 1000,
             "stock_minimo": 1, "stock_critico": 3, "stock_inicial": 0},
        )
        self.assertEqual(respuesta.status_code, 200)
        self.assertFalse(Producto.objects.filter(nombre="X").exists())

    def test_dar_de_baja_producto(self):
        self.client.force_login(self.admin)
        self.client.post(reverse("inventario:cambiar_estado_producto", args=[self.producto.pk]))
        self.producto.refresh_from_db()
        self.assertFalse(self.producto.activo)

    def test_dado_de_baja_se_ve_aparte_y_se_reactiva(self):
        self.client.force_login(self.admin)
        url = reverse("inventario:cambiar_estado_producto", args=[self.producto.pk])
        self.client.post(url, {"activar": "0"})
        lista = reverse("inventario:lista_productos")
        self.assertNotIn(self.producto, self.client.get(lista).context["pagina"])
        respuesta = self.client.get(lista, {"estado": "baja"})
        self.assertEqual(list(respuesta.context["pagina"]), [self.producto])
        self.assertContains(respuesta, "Reactivar")
        self.client.post(url, {"activar": "1"})
        self.producto.refresh_from_db()
        self.assertTrue(self.producto.activo)
        # El vendedor no ve los dados de baja (solo el administrador los reactiva)
        self.client.force_login(self.vendedor)
        self.client.post(url, {"activar": "0"})  # sin permiso: no cambia
        self.producto.refresh_from_db()
        self.assertTrue(self.producto.activo)
        self.assertIn(self.producto, self.client.get(lista, {"estado": "baja"}).context["pagina"])

    def test_crear_carta_normaliza_codigo(self):
        self.client.force_login(self.vendedor)
        self.client.post(
            reverse("inventario:crear_carta"),
            {"codigo": " gd01-002 ", "variante": "NORMAL", "nombre": "Zaku", "expansion": self.expansion.pk,
             "rareza": "C", "tipo": "UNIDAD", "color": "VERDE"},
        )
        self.assertTrue(Carta.objects.filter(codigo="GD01-002").exists())

    def test_crear_carta_repetida_muestra_error(self):
        self.client.force_login(self.vendedor)
        respuesta = self.client.post(
            reverse("inventario:crear_carta"),
            {"codigo": "GD01-001", "variante": "NORMAL", "nombre": "Repetida", "expansion": self.expansion.pk,
             "rareza": "C", "tipo": "UNIDAD", "color": ""},
        )
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(Carta.objects.filter(codigo="GD01-001").count(), 1)

    def test_agregar_estado_a_carta(self):
        self.client.force_login(self.vendedor)
        url = reverse("inventario:agregar_stock_carta", args=[self.carta.pk])
        self.client.post(url, {"estado": "LP", "precio": 12000, "stock_inicial": 2})
        stock_lp = StockCarta.objects.get(carta=self.carta, estado="LP")
        self.assertEqual((stock_lp.precio, stock_lp.stock), (12000, 2))

        # El mismo estado no se puede agregar dos veces
        respuesta = self.client.post(url, {"estado": "LP", "precio": 1, "stock_inicial": 0})
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(StockCarta.objects.filter(carta=self.carta, estado="LP").count(), 1)

    def test_vendedor_registra_entrada_y_salida(self):
        self.client.force_login(self.vendedor)
        url = reverse("inventario:movimiento_carta", args=[self.stock_nm.pk])
        self.client.post(url, {"tipo": "ENTRADA", "cantidad": 5, "motivo": "Compra"})
        self.client.post(url, {"tipo": "SALIDA", "cantidad": 2, "motivo": "Dañada", "causa": "MERMA"})
        self.stock_nm.refresh_from_db()
        self.assertEqual(self.stock_nm.stock, 3)

    def test_salida_mayor_al_stock_muestra_error(self):
        self.client.force_login(self.vendedor)
        respuesta = self.client.post(
            reverse("inventario:movimiento_carta", args=[self.stock_nm.pk]),
            {"tipo": "SALIDA", "cantidad": 1, "motivo": "Revisión", "causa": "OTRA"},
        )
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Stock insuficiente")

    def test_vendedor_no_puede_ajustar(self):
        self.client.force_login(self.vendedor)
        self.client.post(
            reverse("inventario:movimiento_producto", args=[self.producto.pk]),
            {"tipo": "AJUSTE", "cantidad": 50, "motivo": "x"},
        )
        self.producto.refresh_from_db()
        self.assertEqual(self.producto.stock, 0)

    def test_admin_ajusta_stock(self):
        self.client.force_login(self.admin)
        self.client.post(
            reverse("inventario:movimiento_producto", args=[self.producto.pk]),
            {"tipo": "AJUSTE", "cantidad": 4, "motivo": "Conteo"},
        )
        self.producto.refresh_from_db()
        self.assertEqual(self.producto.stock, 4)

    def test_filtros_de_cartas(self):
        self.client.force_login(self.vendedor)
        respuesta = self.client.get(reverse("inventario:lista_cartas"), {"busqueda": "gundam", "color": "AZUL"})
        self.assertEqual(list(respuesta.context["pagina"]), [self.carta])
        respuesta = self.client.get(reverse("inventario:lista_cartas"), {"color": "ROJO"})
        self.assertEqual(list(respuesta.context["pagina"]), [])


# --- Etapa 2b: apertura de sellado ---


class AperturaTests(DatosBase):
    def setUp(self):
        super().setUp()
        registrar_movimiento(self.producto, Tipo.ENTRADA, 4, self.admin)
        self.client.force_login(self.vendedor)

    def crear(self, cantidad=1):
        return self.client.post(reverse("inventario:crear_apertura"), {"producto": self.producto.pk, "cantidad": cantidad})

    def filas(self, *filas):
        """Datos del formset de cartas: cada fila es un dict con codigo, variante, estado, cantidad, precio."""
        datos = {"form-TOTAL_FORMS": "15", "form-INITIAL_FORMS": "0"}
        filas = list(filas) + [{}] * (15 - len(filas))
        for i, fila in enumerate(filas):
            # Como el navegador: las listas desplegables siempre envían su valor
            fila = {"codigo": "", "variante": "NORMAL", "estado": "NM", "cantidad": "", "precio": "", **fila}
            for campo, valor in fila.items():
                datos[f"form-{i}-{campo}"] = valor
        return datos

    def test_crear_apertura_descuenta_producto(self):
        respuesta = self.crear(2)
        apertura = Apertura.objects.get()
        self.assertRedirects(respuesta, reverse("inventario:detalle_apertura", args=[apertura.pk]))
        self.producto.refresh_from_db()
        self.assertEqual(self.producto.stock, 2)
        movimiento = self.producto.movimientos.get(tipo=Tipo.APERTURA)
        self.assertEqual((movimiento.cantidad, movimiento.referencia), (-2, apertura.folio))
        self.assertEqual(apertura.usuario, self.vendedor)

    def test_no_abre_mas_que_el_stock(self):
        respuesta = self.crear(10)
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(Apertura.objects.count(), 0)
        self.producto.refresh_from_db()
        self.assertEqual(self.producto.stock, 4)

    def test_ingresar_cartas_suma_stock_y_crea_estados(self):
        self.crear(1)
        apertura = Apertura.objects.get()
        url = reverse("inventario:detalle_apertura", args=[apertura.pk])
        respuesta = self.client.post(url, self.filas(
            {"codigo": "gd01-001", "cantidad": 2},                              # NM ya existe
            {"codigo": "GD01-001", "estado": "LP", "cantidad": 1, "precio": 11000},  # estado nuevo
        ))
        self.assertRedirects(respuesta, url)
        self.stock_nm.refresh_from_db()
        self.assertEqual(self.stock_nm.stock, 2)
        stock_lp = StockCarta.objects.get(carta=self.carta, estado="LP")
        self.assertEqual((stock_lp.stock, stock_lp.precio), (1, 11000))
        self.assertEqual(apertura.movimientos_cartas().count(), 2)
        self.assertTrue(all(m.referencia == apertura.folio for m in apertura.movimientos_cartas()))

    def test_estado_nuevo_sin_precio_no_guarda_nada(self):
        self.crear(1)
        apertura = Apertura.objects.get()
        respuesta = self.client.post(
            reverse("inventario:detalle_apertura", args=[apertura.pk]),
            self.filas({"codigo": "GD01-001", "cantidad": 2}, {"codigo": "GD01-001", "estado": "HP", "cantidad": 1}),
        )
        self.assertEqual(respuesta.status_code, 200)
        self.stock_nm.refresh_from_db()
        self.assertEqual(self.stock_nm.stock, 0)

    def test_carta_inexistente_muestra_error(self):
        self.crear(1)
        apertura = Apertura.objects.get()
        respuesta = self.client.post(
            reverse("inventario:detalle_apertura", args=[apertura.pk]), self.filas({"codigo": "GD99-999", "cantidad": 1})
        )
        self.assertContains(respuesta, "no existe")

    def test_formulario_vacio_no_hace_nada(self):
        self.crear(1)
        apertura = Apertura.objects.get()
        respuesta = self.client.post(reverse("inventario:detalle_apertura", args=[apertura.pk]), self.filas())
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(apertura.movimientos_cartas().count(), 0)

    def test_cliente_no_accede(self):
        self.client.force_login(self.cliente)
        self.assertEqual(self.client.get(reverse("inventario:crear_apertura")).status_code, 403)


# --- Etapa 2b: códigos QR ---


@override_settings(SITIO_URL="")
class QrTests(DatosBase):
    def test_qr_abre_la_ficha_de_la_tienda_sin_login(self):
        respuesta = self.client.get(reverse("inventario:precio_publico", args=[self.stock_nm.pk]))
        ficha = reverse("tienda:detalle_carta", args=[self.carta.pk])
        self.assertRedirects(respuesta, f"{ficha}?estado=NM")

    def test_la_ficha_destaca_el_estado_de_la_etiqueta_con_su_precio_actual(self):
        cambiar_precio(self.stock_nm, 17990, self.admin)
        registrar_movimiento(self.stock_nm, Tipo.ENTRADA, 1, self.admin)
        respuesta = self.client.get(reverse("inventario:precio_publico", args=[self.stock_nm.pk]), follow=True)
        self.assertContains(respuesta, "$17.990")
        self.assertContains(respuesta, "En vitrina")
        self.assertContains(respuesta, 'class="fila-escaneada"')

    def test_etiqueta_de_un_estado_ya_vendido_avisa_y_muestra_los_otros(self):
        otro = StockCarta.objects.create(carta=self.carta, estado="LP", precio=12000)
        registrar_movimiento(otro, Tipo.ENTRADA, 1, self.admin)
        respuesta = self.client.get(reverse("inventario:precio_publico", args=[self.stock_nm.pk]), follow=True)
        self.assertContains(respuesta, "de la etiqueta ya se vendió")
        self.assertContains(respuesta, "$12.000")
        self.assertNotContains(respuesta, "En vitrina")

    def test_pagina_publica_de_carta_inactiva_da_404(self):
        self.carta.activo = False
        self.carta.save()
        self.assertEqual(self.client.get(reverse("inventario:precio_publico", args=[self.stock_nm.pk])).status_code, 404)

    def test_permisos_de_impresion(self):
        url = reverse("inventario:seleccionar_qr")
        self.assertEqual(self.client.get(url).status_code, 302)  # anónimo
        self.client.force_login(self.vendedor)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_persona_de_confianza_con_permiso(self):
        permiso = Permission.objects.get(codename="imprimir_qr")
        self.vendedor.user_permissions.add(permiso)
        self.client.force_login(self.vendedor)
        self.assertEqual(self.client.get(reverse("inventario:seleccionar_qr")).status_code, 200)

    def test_hoja_de_etiquetas_con_copias(self):
        self.client.force_login(self.admin)
        respuesta = self.client.get(
            reverse("inventario:imprimir_qr"), {"s": [self.stock_nm.pk], f"c{self.stock_nm.pk}": "3"}
        )
        self.assertEqual(len(respuesta.context["etiquetas"]), 3)
        self.assertContains(respuesta, '<div class="etiqueta">', count=3)
        self.assertTrue(respuesta.context["sin_sitio_url"])

    def test_hoja_sin_seleccion_vuelve(self):
        self.client.force_login(self.admin)
        respuesta = self.client.get(reverse("inventario:imprimir_qr"))
        self.assertRedirects(respuesta, reverse("inventario:seleccionar_qr"))

    def test_url_del_qr_usa_sitio_url(self):
        fabrica = RequestFactory()
        with override_settings(SITIO_URL="https://emperortcg.cl"):
            url = url_publica(fabrica.get("/"), self.stock_nm)
        self.assertEqual(url, f"https://emperortcg.cl/inventario/p/{self.stock_nm.pk}/")
        self.assertEqual(url_publica(fabrica.get("/"), self.stock_nm), f"http://testserver/inventario/p/{self.stock_nm.pk}/")


# --- Etapa 2b: importación Excel ---


def excel(columnas, *filas):
    """Arma un .xlsx en memoria como si lo subiera el usuario."""
    libro = Workbook()
    hoja = libro.active
    hoja.append(columnas)
    for fila in filas:
        hoja.append(fila)
    archivo = BytesIO()
    libro.save(archivo)
    return SimpleUploadedFile("datos.xlsx", archivo.getvalue())


COLUMNAS_CARTAS = ["codigo", "variante", "nombre", "expansion", "rareza", "tipo", "color", "estado", "precio", "stock"]
COLUMNAS_PRODUCTOS = ["sku", "nombre", "categoria", "expansion", "precio", "stock", "stock_minimo", "stock_critico"]


class ImportarCartasTests(DatosBase):
    def test_crea_cartas_estados_y_stock(self):
        resumen = importar_cartas(excel(
            COLUMNAS_CARTAS,
            ["GD01-002", "", "Zaku II", "gd01", "c", "Unidad", "verde", "NM", "$1.990", 4],
            ["GD01-002", "", "Zaku II", "GD01", "C", "UNIDAD", "VERDE", "LP", 1500, 1],
            ["GD01-001", "+", "Gundam", "GD01", "LR", "UNIDAD", "AZUL", "NM", 45000, 1],
        ), self.admin)
        self.assertEqual(resumen, {"cartas_creadas": 2, "estados_creados": 3, "precios_cambiados": 0, "con_stock": 3})
        zaku = Carta.objects.get(codigo="GD01-002")
        self.assertEqual((zaku.rareza, zaku.tipo, zaku.color), ("C", "UNIDAD", "VERDE"))
        self.assertEqual(StockCarta.objects.get(carta=zaku, estado="NM").stock, 4)
        self.assertEqual(StockCarta.objects.get(carta=zaku, estado="NM").precio, 1990)
        self.assertTrue(Carta.objects.filter(codigo="GD01-001", variante="PLUS").exists())

    def test_actualiza_precio_y_suma_stock_de_existentes(self):
        registrar_movimiento(self.stock_nm, Tipo.ENTRADA, 2, self.admin)
        resumen = importar_cartas(excel(
            COLUMNAS_CARTAS, ["GD01-001", "", "Gundam", "GD01", "LR", "UNIDAD", "AZUL", "NM", 18000, 3],
        ), self.admin)
        self.stock_nm.refresh_from_db()
        self.assertEqual((self.stock_nm.precio, self.stock_nm.stock), (18000, 5))
        self.assertEqual(resumen["precios_cambiados"], 1)
        self.assertEqual(HistorialPrecio.objects.get().precio_anterior, 15000)

    def test_todo_o_nada(self):
        with self.assertRaises(ErrorImportacion) as error:
            importar_cartas(excel(
                COLUMNAS_CARTAS,
                ["GD01-001", "", "Gundam", "GD01", "LR", "UNIDAD", "AZUL", "NM", 18000, 3],
                ["GD01-003", "", "Char", "GD09", "R", "PILOTO", "", "NM", 5000, 1],
                ["GD01-004", "", "Amuro", "GD01", "Z", "PILOTO", "", "NM", 5000, 1],
            ), self.admin)
        errores = " ".join(error.exception.errores)
        self.assertIn("Fila 3", errores)
        self.assertIn("GD09", errores)
        self.assertIn("Fila 4", errores)
        self.stock_nm.refresh_from_db()
        self.assertEqual((self.stock_nm.precio, self.stock_nm.stock), (15000, 0))
        self.assertEqual(Carta.objects.count(), 1)

    def test_nombre_distinto_de_carta_existente_es_error(self):
        with self.assertRaises(ErrorImportacion):
            importar_cartas(excel(
                COLUMNAS_CARTAS, ["GD01-001", "", "Otro nombre", "GD01", "LR", "UNIDAD", "", "NM", 1, 0],
            ), self.admin)

    def test_estado_nuevo_sin_precio_y_fila_repetida(self):
        with self.assertRaises(ErrorImportacion) as error:
            importar_cartas(excel(
                COLUMNAS_CARTAS,
                ["GD01-001", "", "Gundam", "GD01", "LR", "UNIDAD", "", "LP", "", 1],
                ["GD01-001", "", "Gundam", "GD01", "LR", "UNIDAD", "", "NM", 1, 1],
                ["GD01-001", "", "Gundam", "GD01", "LR", "UNIDAD", "", "NM", 1, 1],
            ), self.admin)
        errores = " ".join(error.exception.errores)
        self.assertIn("indique su precio", errores)
        self.assertIn("repetido", errores)

    def test_columnas_faltantes(self):
        with self.assertRaises(ErrorImportacion) as error:
            importar_cartas(excel(["codigo", "nombre"], ["GD01-001", "Gundam"]), self.admin)
        self.assertIn("Faltan columnas", error.exception.errores[0])

    def test_archivo_que_no_es_excel(self):
        with self.assertRaises(ErrorImportacion):
            importar_cartas(SimpleUploadedFile("datos.xlsx", b"esto no es un excel"), self.admin)


class ImportarProductosTests(DatosBase):
    def test_crea_productos_y_suma_por_sku(self):
        resumen = importar_productos(excel(
            COLUMNAS_PRODUCTOS,
            ["", "Starter ST01", "booster box", "", 12990, 5, "", ""],
            [self.producto.sku.lower(), "", "", "", "", 3, "", ""],
        ), self.admin)
        self.assertEqual(resumen, {"creados": 1, "con_stock": 2})
        nuevo = Producto.objects.get(nombre="Starter ST01")
        self.assertEqual((nuevo.stock, nuevo.stock_minimo, nuevo.stock_critico), (5, 5, 2))
        self.producto.refresh_from_db()
        self.assertEqual(self.producto.stock, 3)

    def test_errores_de_productos(self):
        with self.assertRaises(ErrorImportacion) as error:
            importar_productos(excel(
                COLUMNAS_PRODUCTOS,
                ["", "Booster Box GD01", "Booster Box", "", 1000, 0, "", ""],   # ya existe
                ["", "Nuevo", "No existe", "", 1000, 0, "", ""],               # categoría
                ["", "Otro", "Booster Box", "", 0, 0, "", ""],                 # precio
                ["", "Otro 2", "Booster Box", "", 1000, 0, 1, 3],              # crítico > mínimo
                ["ET-9999", "", "", "", "", 1, "", ""],                        # SKU inexistente
            ), self.admin)
        self.assertEqual(len(error.exception.errores), 5)
        self.assertEqual(Producto.objects.count(), 1)


class VistasImportacionTests(DatosBase):
    def test_solo_admin_importa(self):
        self.client.force_login(self.vendedor)
        self.assertEqual(self.client.get(reverse("inventario:importar_cartas")).status_code, 403)
        self.assertEqual(self.client.get(reverse("inventario:importar_productos")).status_code, 403)

    def test_vendedor_descarga_plantillas_validas(self):
        self.client.force_login(self.vendedor)
        for nombre, columnas in (("plantilla_cartas", COLUMNAS_CARTAS), ("plantilla_productos", COLUMNAS_PRODUCTOS)):
            respuesta = self.client.get(reverse(f"inventario:{nombre}"))
            self.assertEqual(respuesta.status_code, 200)
            libro = load_workbook(BytesIO(respuesta.content))
            encabezado = [celda.value for celda in libro.worksheets[0][1]]
            self.assertEqual(encabezado[: len(columnas)], columnas)

    def test_plantilla_de_cartas_se_puede_importar(self):
        """Los ejemplos de la plantilla deben ser válidos tal cual."""
        self.client.force_login(self.admin)
        contenido = self.client.get(reverse("inventario:plantilla_cartas")).content
        resumen = importar_cartas(SimpleUploadedFile("p.xlsx", contenido), self.admin)
        self.assertEqual(resumen["cartas_creadas"], 1)  # el + ; la normal ya existía

    def test_vista_muestra_errores_y_no_importa(self):
        self.client.force_login(self.admin)
        archivo = excel(COLUMNAS_CARTAS, ["GD01-009", "", "X", "NOPE", "C", "UNIDAD", "", "NM", 100, 1])
        respuesta = self.client.post(reverse("inventario:importar_cartas"), {"archivo": archivo})
        self.assertContains(respuesta, "No se importó nada")
        self.assertFalse(Carta.objects.filter(codigo="GD01-009").exists())

    def test_vista_rechaza_otra_extension(self):
        self.client.force_login(self.admin)
        archivo = SimpleUploadedFile("datos.csv", b"codigo,nombre")
        respuesta = self.client.post(reverse("inventario:importar_cartas"), {"archivo": archivo})
        self.assertContains(respuesta, "Solo se aceptan archivos .xlsx")

    def test_vista_previa_y_confirmar(self):
        self.client.force_login(self.admin)
        url = reverse("inventario:importar_cartas")
        archivo = excel(COLUMNAS_CARTAS, ["GD01-009", "", "X", "GD01", "C", "UNIDAD", "", "NM", 100, 1])
        self.assertRedirects(self.client.post(url, {"archivo": archivo}), url)
        previa = self.client.get(url)
        self.assertContains(previa, "Vista previa")
        self.assertContains(previa, "Carta nueva")
        self.assertFalse(Carta.objects.filter(codigo="GD01-009").exists())  # todavía no se guarda

        respuesta = self.client.post(url, {"confirmar": "1"}, follow=True)
        self.assertContains(respuesta, "Importación completada")
        self.assertTrue(Carta.objects.filter(codigo="GD01-009").exists())
        # Confirmar dos veces no importa dos veces
        self.assertContains(self.client.post(url, {"confirmar": "1"}, follow=True), "No hay una importación por confirmar")
        self.assertEqual(Carta.objects.filter(codigo="GD01-009").count(), 1)

    def test_cancelar_no_guarda_nada(self):
        self.client.force_login(self.admin)
        url = reverse("inventario:importar_productos")
        archivo = excel(COLUMNAS_PRODUCTOS, ["", "Caja nueva", "Booster Box", "", 50000, 3, 5, 2])
        self.client.post(url, {"archivo": archivo})
        self.assertContains(self.client.get(url), "Caja nueva")
        self.assertContains(self.client.post(url, {"cancelar": "1"}, follow=True), "Importación cancelada")
        self.assertNotContains(self.client.get(url), "Vista previa")
        self.assertFalse(Producto.objects.filter(nombre="Caja nueva").exists())

    def test_al_confirmar_se_revisa_otra_vez(self):
        self.client.force_login(self.admin)
        url = reverse("inventario:importar_productos")
        archivo = excel(COLUMNAS_PRODUCTOS, ["", "Caja nueva", "Booster Box", "", 50000, 3, 5, 2])
        self.client.post(url, {"archivo": archivo})
        Producto.objects.create(nombre="Caja nueva", categoria=self.categoria, precio=1000)  # alguien la creó entre medio
        respuesta = self.client.post(url, {"confirmar": "1"})
        self.assertContains(respuesta, "No se importó nada")
        self.assertEqual(Producto.objects.filter(nombre="Caja nueva").count(), 1)

    def test_vista_previa_de_productos_muestra_lo_que_cambia(self):
        from .importacion import revisar_productos, vista_previa_productos, leer_productos
        archivo = excel(
            COLUMNAS_PRODUCTOS,
            ["", "Caja nueva", "Booster Box", "", 50000, 3, 5, 2],
            [self.producto.sku, "", "", "", "", 4, "", ""],
        )
        previa = vista_previa_productos(revisar_productos(leer_productos(archivo)))
        nueva, suma = previa["filas"]
        self.assertEqual((nueva["accion"], nueva["stock_actual"], nueva["stock_queda"]), ("Nuevo", None, 3))
        self.assertEqual((suma["accion"], suma["stock_queda"]), ("Suma stock", self.producto.stock + 4))
        self.assertEqual(dict(previa["resumen"]), {"Productos nuevos": 1, "Productos que suman stock": 1, "Unidades que entran": 7})
        self.assertFalse(Producto.objects.filter(nombre="Caja nueva").exists())

    def test_vista_previa_de_cartas_muestra_cambios_de_precio(self):
        from .importacion import leer_cartas, revisar_cartas, vista_previa_cartas
        archivo = excel(COLUMNAS_CARTAS, [self.carta.codigo, "", self.carta.nombre, "GD01", "", "", "", "NM", 18000, 2])
        fila = vista_previa_cartas(revisar_cartas(leer_cartas(archivo)))["filas"][0]
        self.assertEqual(fila["accion"], "Cambia precio y suma stock")
        self.assertEqual((fila["precio_actual"], fila["precio_nuevo"]), (15000, 18000))
        self.stock_nm.refresh_from_db()
        self.assertEqual(self.stock_nm.precio, 15000)  # la vista previa no cambia nada


# --- Expansiones y categorías ---


class ExpansionesCategoriasTests(DatosBase):
    def test_solo_el_administrador_entra(self):
        urls = [
            reverse("inventario:lista_expansiones"),
            reverse("inventario:crear_expansion"),
            reverse("inventario:editar_expansion", args=[self.expansion.pk]),
            reverse("inventario:lista_categorias"),
            reverse("inventario:crear_categoria"),
            reverse("inventario:editar_categoria", args=[self.categoria.pk]),
        ]
        self.client.force_login(self.vendedor)
        for url in urls:
            self.assertEqual(self.client.get(url).status_code, 403, url)
        self.client.force_login(self.admin)
        for url in urls:
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_crear_expansion_normaliza_el_codigo(self):
        self.client.force_login(self.admin)
        datos = {"codigo": " gd02 ", "nombre": "Dual Impact", "fecha_lanzamiento": "2025-11-07"}
        respuesta = self.client.post(reverse("inventario:crear_expansion"), datos)
        self.assertRedirects(respuesta, reverse("inventario:lista_expansiones"))
        self.assertTrue(Expansion.objects.filter(codigo="GD02", nombre="Dual Impact").exists())

    def test_codigo_de_expansion_no_se_repite(self):
        self.client.force_login(self.admin)
        respuesta = self.client.post(reverse("inventario:crear_expansion"), {"codigo": "gd01", "nombre": "Otra"})
        self.assertEqual(respuesta.status_code, 200)
        self.assertIn("codigo", respuesta.context["form"].errors)
        self.assertEqual(Expansion.objects.count(), 1)

    def test_editar_expansion(self):
        self.client.force_login(self.admin)
        url = reverse("inventario:editar_expansion", args=[self.expansion.pk])
        self.client.post(url, {"codigo": "GD01", "nombre": "Newtype Rising (EN)"})
        self.expansion.refresh_from_db()
        self.assertEqual(self.expansion.nombre, "Newtype Rising (EN)")

    def test_nombre_de_categoria_no_se_repite_sin_importar_mayusculas(self):
        self.client.force_login(self.admin)
        respuesta = self.client.post(reverse("inventario:crear_categoria"), {"nombre": "booster box"})
        self.assertIn("nombre", respuesta.context["form"].errors)
        self.assertEqual(Categoria.objects.count(), 1)

    def test_categoria_desactivada_sale_del_formulario_pero_el_producto_se_puede_editar(self):
        self.client.force_login(self.admin)
        self.client.post(reverse("inventario:cambiar_estado_categoria", args=[self.categoria.pk]))
        self.categoria.refresh_from_db()
        self.assertFalse(self.categoria.activo)
        self.assertNotIn(self.categoria, ProductoForm().fields["categoria"].queryset)
        self.assertIn(self.categoria, ProductoForm(instance=self.producto).fields["categoria"].queryset)

    def test_categoria_interna_de_torneos_no_se_gestiona(self):
        interna = Categoria.objects.create(nombre=CATEGORIA_INSCRIPCIONES)
        self.client.force_login(self.admin)
        respuesta = self.client.get(reverse("inventario:lista_categorias"))
        self.assertNotIn(interna, respuesta.context["pagina"].object_list)
        self.assertEqual(self.client.get(reverse("inventario:editar_categoria", args=[interna.pk])).status_code, 404)
        self.assertNotIn(interna, ProductoForm().fields["categoria"].queryset)

    def test_cambiar_estado_de_categoria_es_solo_admin_y_por_post(self):
        url = reverse("inventario:cambiar_estado_categoria", args=[self.categoria.pk])
        self.client.force_login(self.vendedor)
        self.assertEqual(self.client.post(url).status_code, 403)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(url).status_code, 405)
        self.categoria.refresh_from_db()
        self.assertTrue(self.categoria.activo)


# --- Resumen de los listados ---


class ResumenInventarioTests(DatosBase):
    def test_resumen_de_productos_solo_cuenta_los_activos(self):
        registrar_movimiento(self.producto, Tipo.ENTRADA, 1, self.admin)  # bajo y crítico
        sobre = Producto.objects.create(nombre="Sobre GD01", categoria=self.categoria, precio=4990)
        registrar_movimiento(sobre, Tipo.ENTRADA, 20, self.admin)
        baja = Producto.objects.create(nombre="Producto antiguo", categoria=self.categoria, precio=1000, activo=False)
        Producto.objects.filter(pk=baja.pk).update(stock=7)

        self.client.force_login(self.vendedor)
        contexto = self.client.get(reverse("inventario:lista_productos")).context
        resumen = [contexto[c] for c in ("total_productos", "total_unidades", "total_bajo", "total_critico")]
        self.assertEqual(resumen, [2, 21, 1, 1])

    def test_resumen_y_filtro_de_cartas_con_y_sin_stock(self):
        con_stock = Carta.objects.create(
            codigo="GD01-012", nombre="Zaku II", expansion=self.expansion,
            rareza=Carta.Rareza.COMUN, tipo=Carta.Tipo.UNIDAD,
        )
        stock = StockCarta.objects.create(carta=con_stock, estado=StockCarta.Estado.NM, precio=500)
        registrar_movimiento(stock, Tipo.ENTRADA, 3, self.admin)

        self.client.force_login(self.vendedor)
        url = reverse("inventario:lista_cartas")
        contexto = self.client.get(url).context
        resumen = [contexto[c] for c in ("total_cartas", "total_con_stock", "total_sin_stock", "total_unidades")]
        self.assertEqual(resumen, [2, 1, 1, 3])
        self.assertEqual(list(self.client.get(url, {"stock": "con"}).context["pagina"]), [con_stock])
        self.assertEqual(list(self.client.get(url, {"stock": "sin"}).context["pagina"]), [self.carta])


# --- Imágenes subidas ---


def imagen(nombre, formato):
    buffer = BytesIO()
    Image.new("RGB", (10, 14), "purple").save(buffer, formato)
    return SimpleUploadedFile(nombre, buffer.getvalue())


class ImagenesTests(DatosBase):
    def form_carta(self, archivo):
        datos = {
            "codigo": "GD01-050", "variante": Carta.Variante.NORMAL, "nombre": "Zaku", "expansion": self.expansion.pk,
            "rareza": Carta.Rareza.COMUN, "tipo": Carta.Tipo.UNIDAD, "color": Carta.Color.VERDE,
        }
        return CartaForm(datos, {"imagen": archivo})

    def test_acepta_png_jpg_y_webp(self):
        for nombre, formato in (("a.png", "PNG"), ("a.jpg", "JPEG"), ("a.webp", "WEBP")):
            self.assertTrue(self.form_carta(imagen(nombre, formato)).is_valid(), nombre)

    def test_rechaza_otros_formatos(self):
        form = self.form_carta(imagen("a.gif", "GIF"))
        self.assertFalse(form.is_valid())
        self.assertIn("imagen", form.errors)

    def test_rechaza_imagenes_grandes(self):
        with mock.patch("inventario.forms.MAX_IMAGEN_BYTES", 10):
            form = self.form_carta(imagen("a.png", "PNG"))
            self.assertFalse(form.is_valid())
        self.assertIn("5 MB", str(form.errors["imagen"]))

    def test_editar_sin_cambiar_la_imagen_no_la_revisa(self):
        datos = {
            "nombre": self.producto.nombre, "categoria": self.categoria.pk, "expansion": self.expansion.pk,
            "precio": 89990, "stock_minimo": 5, "stock_critico": 2,
        }
        self.assertTrue(ProductoForm(datos, instance=self.producto).is_valid())


# --- Pausar venta ---


def imagen_bytes(formato="PNG"):
    buffer = BytesIO()
    Image.new("RGB", (50, 70), "purple").save(buffer, formato)
    return buffer.getvalue()


def zip_con(archivos):
    import zipfile

    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w") as comprimido:
        for nombre, contenido in archivos.items():
            comprimido.writestr(nombre, contenido)
    return SimpleUploadedFile("imagenes.zip", buffer.getvalue(), content_type="application/zip")


class ImagenesCartasTests(DatosBase):
    """Carga masiva de imágenes (Cartas sueltas → Imágenes)."""

    def setUp(self):
        super().setUp()
        import shutil
        import tempfile

        carpeta = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, carpeta, ignore_errors=True)
        ajuste = override_settings(MEDIA_ROOT=carpeta)
        ajuste.enable()
        self.addCleanup(ajuste.disable)
        self.alternativa = Carta.objects.create(
            codigo="GD01-001", variante=Carta.Variante.PLUS, nombre="Gundam", expansion=self.expansion,
            rareza=Carta.Rareza.LEGEND_RARE, tipo=Carta.Tipo.UNIDAD, color=Carta.Color.AZUL,
        )
        self.url = reverse("inventario:imagenes_cartas")

    def test_leer_codigo_y_variante_del_nombre(self):
        from .imagenes_cartas import leer_codigo

        V = Carta.Variante
        casos = {
            "GD01-001.png": ("GD01-001", V.NORMAL), "gd01-001 Gundam.jpg": ("GD01-001", V.NORMAL),
            "GD01-001+.png": ("GD01-001", V.PLUS), "GD01-001_p1.webp": ("GD01-001", V.PLUS),
            "GD01-001++.png": ("GD01-001", V.PLUS_PLUS), "GD01-001_p2.png": ("GD01-001", V.PLUS_PLUS),
            "carpeta/GD02-054.png": ("GD02-054", V.NORMAL), "foto.png": (None, None),
        }
        for nombre, esperado in casos.items():
            self.assertEqual(leer_codigo(nombre), esperado, nombre)

    def test_zip_asigna_por_codigo_y_avisa_lo_que_no_calza(self):
        self.client.force_login(self.admin)
        archivo = zip_con({
            "cartas/GD01-001.png": imagen_bytes(), "cartas/GD01-001_p1.jpg": imagen_bytes("JPEG"),
            "GD09-999.png": imagen_bytes(), "GD01-001++.png": imagen_bytes(),  # no existen esas cartas
            "foto.png": imagen_bytes(),  # sin código
            "notas.txt": b"hola", "__MACOSX/cartas/._GD01-001.png": b"basura",
        })
        respuesta = self.client.post(self.url, {"archivos": [archivo]})
        self.assertEqual(respuesta.status_code, 200)
        resultado = respuesta.context["resultado"]
        self.assertEqual(sorted(c.pk for c in resultado["asignadas"]), sorted([self.carta.pk, self.alternativa.pk]))
        self.assertEqual(len(resultado["sin_carta"]), 3)
        self.assertEqual(resultado["ignorados"], 1)
        self.carta.refresh_from_db()
        self.alternativa.refresh_from_db()
        self.assertTrue(self.carta.imagen.name.startswith("cartas/GD01-001"))
        self.assertTrue(self.alternativa.imagen.name.startswith("cartas/GD01-001_p1"))
        self.assertContains(respuesta, "Se cargaron 2 imágenes")

    def test_varias_imagenes_reemplazan_la_anterior_y_rechazan_las_malas(self):
        self.client.force_login(self.admin)
        self.client.post(self.url, {"archivos": [SimpleUploadedFile("GD01-001.png", imagen_bytes())]})
        self.carta.refresh_from_db()
        anterior = self.carta.imagen.name
        respuesta = self.client.post(self.url, {"archivos": [
            SimpleUploadedFile("GD01-001.jpg", imagen_bytes("JPEG")),
            SimpleUploadedFile("GD01-001+.png", b"no soy una imagen"),
        ]})
        resultado = respuesta.context["resultado"]
        self.assertEqual((len(resultado["asignadas"]), resultado["reemplazadas"], len(resultado["errores"])), (1, 1, 1))
        self.carta.refresh_from_db()
        self.assertNotEqual(self.carta.imagen.name, anterior)
        self.assertFalse(self.carta.imagen.storage.exists(anterior))  # la anterior se borra
        self.alternativa.refresh_from_db()
        self.assertFalse(self.alternativa.imagen)

    def test_otros_archivos_y_zip_danado_no_cargan_nada(self):
        self.client.force_login(self.admin)
        respuesta = self.client.post(self.url, {"archivos": [SimpleUploadedFile("lista.xlsx", b"x")]})
        self.assertIn("archivos", respuesta.context["form"].errors)
        respuesta = self.client.post(self.url, {"archivos": [SimpleUploadedFile("malo.zip", b"no es zip")]})
        self.assertIn("dañado", str(respuesta.context["form"].errors["archivos"]))
        self.assertIsNone(respuesta.context["resultado"])

    def descargar(self, respuestas, *argumentos):
        """Corre descargar_imagenes_cartas sin internet: `respuestas` dice qué devuelve cada URL."""
        from io import StringIO

        from django.core.management import call_command

        pedidas = []

        def abrir(pedido, timeout, context):
            self.assertIsNotNone(context)  # siempre valida el certificado
            pedidas.append(pedido.full_url)
            respuesta = respuestas(pedido.full_url)
            if isinstance(respuesta, Exception):
                raise respuesta
            return mock.MagicMock(**{"__enter__.return_value.read.return_value": respuesta})

        modulo = "inventario.management.commands.descargar_imagenes_cartas"
        salida = StringIO()
        with mock.patch(f"{modulo}.urlopen", abrir), mock.patch(f"{modulo}.PAUSA", 0):
            call_command("descargar_imagenes_cartas", *argumentos, stdout=salida)
        return pedidas, salida.getvalue()

    def test_descarga_las_oficiales_solo_de_las_que_faltan(self):
        from urllib.error import HTTPError

        def respuestas(url):
            if url.endswith("/GD01-001.webp"):
                return imagen_bytes()
            return HTTPError(url, 404, "Not Found", None, None)

        pedidas, salida = self.descargar(respuestas)
        self.assertEqual(pedidas, [
            "https://www.gundam-gcg.com/en/images/cards/card/GD01-001.webp",
            "https://www.gundam-gcg.com/en/images/cards/card/GD01-001_p1.webp",
        ])
        self.assertIn("1 imágenes cargadas", salida)
        self.assertIn("GD01-001_p1 (HTTP 404)", salida)
        self.carta.refresh_from_db()
        self.assertTrue(self.carta.imagen.name.startswith("cartas/GD01-001"))

        pedidas, _ = self.descargar(respuestas)  # la segunda vez solo intenta la que falta
        self.assertEqual(len(pedidas), 1)
        self.assertTrue(pedidas[0].endswith("_p1.webp"))

    def test_descarga_la_imagen_oficial_del_sellado(self):
        from .catalogo import IMAGENES_SELLADO

        sobre = Producto.objects.create(nombre="Sobre Newtype Rising [GD01]", categoria=self.categoria, precio=3990)
        Producto.objects.create(nombre="Micas Dragon Shield Matte negras (100 unidades)", categoria=self.categoria,
                                precio=12990)
        pedidas, salida = self.descargar(lambda url: imagen_bytes(), "--todas")
        self.assertIn(IMAGENES_SELLADO["sobre_gd01"], pedidas)
        self.assertEqual(len(pedidas), 3)  # 2 cartas + el sobre (las micas no tienen imagen oficial)
        sobre.refresh_from_db()
        self.assertTrue(sobre.imagen.name.startswith("productos/sobre_gd01"))
        self.assertIn("sin imagen oficial", salida)
        self.assertIn("Micas Dragon Shield", salida)

    def test_sin_internet_se_detiene(self):
        from urllib.error import URLError

        from django.core.management import CommandError

        with mock.patch("inventario.management.commands.descargar_imagenes_cartas.MAX_FALLAS_SEGUIDAS", 2):
            with self.assertRaises(CommandError):
                self.descargar(lambda url: URLError("sin conexión"))
        self.carta.refresh_from_db()
        self.assertFalse(self.carta.imagen)

    def test_solo_administrador(self):
        self.client.force_login(self.vendedor)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.client.force_login(self.admin)
        respuesta = self.client.get(reverse("inventario:lista_cartas"))
        self.assertContains(respuesta, self.url)


class PausarVentaTests(DatosBase):
    def setUp(self):
        super().setUp()
        registrar_movimiento(self.stock_nm, MovimientoStock.Tipo.ENTRADA, 3, self.admin)
        self.url = reverse("inventario:pausar_venta_carta", args=[self.carta.pk])

    def test_solo_admin_y_por_post(self):
        self.client.force_login(self.vendedor)
        self.assertEqual(self.client.post(self.url).status_code, 403)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(self.url).status_code, 405)

    def test_pausar_y_reanudar(self):
        self.client.force_login(self.admin)
        self.client.post(self.url, {"motivo": "Subió de precio"})
        self.carta.refresh_from_db()
        self.assertFalse(self.carta.en_venta)
        self.assertEqual((self.carta.motivo_pausa, self.carta.pausada_por), ("Subió de precio", self.admin))
        self.assertTrue(self.carta.activo)
        self.stock_nm.refresh_from_db()
        self.assertEqual(self.stock_nm.stock, 3)  # el inventario no cambia

        ficha = self.client.get(reverse("inventario:detalle_carta", args=[self.carta.pk]))
        self.assertContains(ficha, "Pausada en el catálogo")
        self.assertContains(ficha, "Subió de precio")
        lista = self.client.get(reverse("inventario:lista_cartas"), {"venta": "pausada"})
        self.assertContains(lista, "Gundam")
        self.assertNotContains(self.client.get(reverse("inventario:lista_cartas"), {"venta": "en_venta"}), ">Gundam<")

        self.client.post(self.url)
        self.carta.refresh_from_db()
        self.assertTrue(self.carta.en_venta)
        self.assertEqual((self.carta.motivo_pausa, self.carta.fecha_pausa), ("", None))

    def test_no_se_vende_en_el_pos_ni_muestra_precio_en_el_qr(self):
        self.carta.pausar_venta(self.admin)
        self.client.force_login(self.vendedor)
        respuesta = self.client.get(reverse("ventas:pos"), {"busqueda": "gundam"})
        self.assertNotIn(self.stock_nm, list(respuesta.context["cartas"]))
        publica = self.client.get(reverse("inventario:precio_publico", args=[self.stock_nm.pk]), follow=True)
        self.assertContains(publica, "no está a la venta")
        self.assertNotContains(publica, "$15.000")

    def test_se_puede_publicar_en_se_busca(self):
        from compras.forms import CartaBuscadaForm

        self.carta.pausar_venta(self.admin)
        self.assertIn(self.carta, CartaBuscadaForm().fields["carta"].queryset)


class DarDeBajaCartaTests(DatosBase):
    """Baja lógica de una carta (como el producto sellado) y su reactivación."""

    def setUp(self):
        super().setUp()
        registrar_movimiento(self.stock_nm, MovimientoStock.Tipo.ENTRADA, 3, self.admin)
        self.url = reverse("inventario:cambiar_estado_carta", args=[self.carta.pk])

    def test_solo_admin_y_por_post(self):
        self.client.force_login(self.vendedor)
        self.assertEqual(self.client.post(self.url, {"activar": "0"}).status_code, 403)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(self.url).status_code, 405)
        self.assertContains(self.client.get(reverse("inventario:detalle_carta", args=[self.carta.pk])), "Dar de baja")

    def test_dar_de_baja_la_saca_de_todo_y_reactivar_la_devuelve(self):
        from compras.models import CartaBuscada
        from compras.servicios import cartas_buscadas_vigentes

        buscada = CartaBuscada.objects.create(
            carta=self.carta, cantidad=2, porcentaje=70, vigente_hasta=timezone.now() + timedelta(days=5),
            creada_por=self.admin,
        )
        self.client.force_login(self.admin)
        respuesta = self.client.post(self.url, {"activar": "0"})
        self.assertRedirects(respuesta, reverse("inventario:lista_cartas"))
        self.carta.refresh_from_db()
        self.assertFalse(self.carta.activo)
        self.stock_nm.refresh_from_db()
        self.assertEqual(self.stock_nm.stock, 3)  # el stock y el historial se conservan

        lista = reverse("inventario:lista_cartas")
        self.assertNotContains(self.client.get(lista), ">Gundam<")
        dadas_de_baja = self.client.get(lista, {"estado": "baja"})
        self.assertContains(dadas_de_baja, "Reactivar")
        self.assertEqual(list(dadas_de_baja.context["pagina"]), [self.carta])
        self.assertEqual(self.client.get(reverse("tienda:detalle_carta", args=[self.carta.pk])).status_code, 404)
        self.assertNotIn(buscada, cartas_buscadas_vigentes())
        ficha = self.client.get(reverse("inventario:detalle_carta", args=[self.carta.pk]))
        self.assertContains(ficha, "Carta dada de baja")
        self.assertNotContains(ficha, "Ver en la tienda")
        self.assertNotContains(ficha, reverse("inventario:movimiento_carta", args=[self.stock_nm.pk]))
        precio = reverse("inventario:cambiar_precio_carta", args=[self.stock_nm.pk])
        self.assertEqual(self.client.post(precio, {"precio": 999}).status_code, 404)

        self.client.post(self.url, {"activar": "0"})  # presionar dos veces no la reactiva
        self.carta.refresh_from_db()
        self.assertFalse(self.carta.activo)

        respuesta = self.client.post(self.url, {"activar": "1"})
        self.assertRedirects(respuesta, reverse("inventario:detalle_carta", args=[self.carta.pk]))
        self.carta.refresh_from_db()
        self.assertTrue(self.carta.activo)
        self.assertIn(buscada, cartas_buscadas_vigentes())

    def test_el_vendedor_no_ve_las_dadas_de_baja(self):
        self.carta.activo = False
        self.carta.save()
        self.client.force_login(self.vendedor)
        respuesta = self.client.get(reverse("inventario:lista_cartas"), {"estado": "baja"})
        self.assertEqual(list(respuesta.context["pagina"]), [])

    def test_la_lista_de_deseos_espera_y_avisa_al_reactivar(self):
        from tienda.models import Deseo

        self.cliente.email = "cliente@correo.cl"
        self.cliente.email_verificado = True
        self.cliente.save()
        Deseo.objects.create(cliente=self.cliente, carta=self.carta, esperando_stock=False)
        self.client.force_login(self.admin)
        self.client.post(self.url, {"activar": "0"})
        self.assertTrue(Deseo.objects.get().esperando_stock)  # dada de baja: espera
        self.client.force_login(self.cliente)
        deseos = self.client.get(reverse("tienda:mis_deseos"))
        self.assertContains(deseos, "No disponible por ahora")

        self.client.force_login(self.admin)
        self.client.post(self.url, {"activar": "1"})
        self.assertFalse(Deseo.objects.get().esperando_stock)  # vuelve con stock: aviso enviado


class TopesTests(DatosBase):
    def test_precio_y_cantidades_con_maximo(self):
        self.client.force_login(self.admin)
        respuesta = self.client.post(reverse("inventario:cambiar_precio_carta", args=[self.stock_nm.pk]),
                                     {"precio": 99_999_999}, follow=True)
        self.stock_nm.refresh_from_db()
        self.assertEqual(self.stock_nm.precio, 15000)
        from .forms import MovimientoForm, StockCartaForm

        self.assertIn("cantidad", MovimientoForm({"tipo": "ENTRADA", "cantidad": 10**9, "motivo": "x"}).errors)
        form = StockCartaForm({"estado": "LP", "precio": 10**8, "stock_inicial": 10**6}, carta=self.carta)
        self.assertEqual(set(form.errors), {"precio", "stock_inicial"})

    def test_importacion_rechaza_numeros_gigantes(self):
        from .importacion import _entero

        errores = []
        self.assertIsNone(_entero("99999999999", "precio", errores, 2, minimo=1))
        self.assertIsNone(_entero("100000", "stock", errores, 3))
        self.assertEqual(len(errores), 2)
        self.assertEqual(_entero("$15.990", "precio", [], 4, minimo=1), 15990)


class CargarCatalogoTests(TestCase):
    def test_carga_catalogo_y_cuentas_sin_duplicar(self):
        from io import StringIO

        from django.core.management import call_command

        call_command("cargar_catalogo", stdout=StringIO())
        self.assertEqual(Carta.objects.count(), 294)
        self.assertEqual(Carta.objects.filter(expansion__codigo="GD02").values("codigo").distinct().count(), 130)
        self.assertEqual(
            sorted(Usuario.objects.values_list("username", "rol")),
            [("admin", "ADMINISTRADOR"), ("cliente", "CLIENTE"), ("vendedor", "VENDEDOR")],
        )
        self.assertTrue(Usuario.objects.get(username="admin").check_password("Emperor-Admin-2026"))
        gundam = Carta.objects.get(codigo="GD01-001", variante=Carta.Variante.NORMAL)
        self.assertEqual((gundam.rareza, gundam.tipo, gundam.color), ("LR", "UNIDAD", "AZUL"))
        self.assertTrue(StockCarta.objects.filter(stock__gt=0).exists())
        caja = Producto.objects.get(nombre__startswith="Caja Newtype")
        self.assertEqual((caja.stock, caja.costo_promedio), (4, 55240))  # 65% de 84.990
        self.assertEqual(caja.movimientos.get().tipo, Tipo.RECEPCION)

        call_command("cargar_catalogo", stdout=StringIO())  # segunda vez no duplica
        self.assertEqual(Carta.objects.count(), 294)
        self.assertEqual(Usuario.objects.count(), 3)
        self.assertEqual(Recepcion.objects.count(), 1)


# --- Costos, recepciones, kardex y código de barras ---


class CostoPromedioTests(DatosBase):
    def setUp(self):
        super().setUp()
        abrir_caja()  # sin caja abierta no se vende en el local

    def test_promedio_ponderado(self):
        registrar_movimiento(self.producto, Tipo.ENTRADA, 10, self.admin, costo_unitario=60000)
        registrar_movimiento(self.producto, Tipo.ENTRADA, 5, self.admin, costo_unitario=75000)
        self.producto.refresh_from_db()
        self.assertEqual(self.producto.costo_promedio, 65000)  # (10×60.000 + 5×75.000) / 15

    def test_sin_costo_previo_toma_el_de_la_entrada(self):
        registrar_movimiento(self.producto, Tipo.ENTRADA, 4, self.admin)  # stock sin costo
        registrar_movimiento(self.producto, Tipo.ENTRADA, 2, self.admin, costo_unitario=50000)
        self.producto.refresh_from_db()
        self.assertEqual(self.producto.costo_promedio, 50000)

    def test_salida_guarda_el_costo_y_no_cambia_el_promedio(self):
        registrar_movimiento(self.producto, Tipo.ENTRADA, 10, self.admin, costo_unitario=60000)
        salida = registrar_movimiento(
            self.producto, Tipo.SALIDA, 1, self.admin, "Caja dañada", causa=MovimientoStock.Causa.MERMA
        )
        self.assertEqual((salida.costo_unitario, salida.causa), (60000, "MERMA"))
        self.producto.refresh_from_db()
        self.assertEqual(self.producto.costo_promedio, 60000)

    def test_costo_solo_en_entradas(self):
        registrar_movimiento(self.producto, Tipo.ENTRADA, 2, self.admin)
        with self.assertRaises(ValueError):
            registrar_movimiento(self.producto, Tipo.SALIDA, 1, self.admin, costo_unitario=1000)

    def test_la_venta_guarda_el_costo_en_el_detalle(self):
        from ventas.models import Venta
        from ventas.servicios import crear_venta

        registrar_movimiento(self.producto, Tipo.ENTRADA, 3, self.admin, costo_unitario=60000)
        venta = crear_venta([(self.producto, 1)], self.vendedor, canal=Venta.Canal.POS,
                            medio_pago=Venta.MedioPago.EFECTIVO)
        self.assertEqual(venta.detalles.get().costo_unitario, 60000)

    def test_salida_desde_el_formulario_exige_causa(self):
        registrar_movimiento(self.producto, Tipo.ENTRADA, 3, self.admin)
        self.client.force_login(self.vendedor)
        url = reverse("inventario:movimiento_producto", args=[self.producto.pk])
        respuesta = self.client.post(url, {"tipo": "SALIDA", "cantidad": 1, "motivo": "Se rompió"})
        self.assertContains(respuesta, "Indica por qué sale la mercadería")
        self.client.post(url, {"tipo": "SALIDA", "cantidad": 1, "motivo": "Se rompió", "causa": "MERMA"})
        self.assertEqual(self.producto.movimientos.filter(tipo=Tipo.SALIDA, causa="MERMA").count(), 1)

    def test_el_vendedor_no_puede_indicar_costo(self):
        self.client.force_login(self.vendedor)
        url = reverse("inventario:movimiento_producto", args=[self.producto.pk])
        self.client.post(url, {"tipo": "ENTRADA", "cantidad": 2, "motivo": "Llegó", "costo_unitario": 1})
        self.producto.refresh_from_db()
        self.assertEqual((self.producto.stock, self.producto.costo_promedio), (2, 0))


class RecepcionTests(DatosBase):
    def setUp(self):
        super().setUp()
        from datetime import date
        from .models import Proveedor
        self.hoy = date.today()
        self.proveedor = Proveedor.objects.create(nombre="Distribuidora", rut="76.086.428-5")
        self.sobre = Producto.objects.create(nombre="Sobre GD01", categoria=self.categoria, precio=4000)

    def lineas_post(self, lineas, **extra):
        datos = {"proveedor": self.proveedor.pk, "documento": "F-100", "fecha_documento": self.hoy.isoformat(),
                 "lineas-TOTAL_FORMS": 8, "lineas-INITIAL_FORMS": 0, **extra}
        for i, (producto, cantidad, costo) in enumerate(lineas):
            datos.update({f"lineas-{i}-producto": producto.pk, f"lineas-{i}-cantidad": cantidad,
                          f"lineas-{i}-costo_unitario": costo})
        return datos

    def test_recepcion_suma_stock_y_costo(self):
        from .recepciones import registrar_recepcion
        recepcion = registrar_recepcion(
            self.proveedor, "F-1", self.hoy, [(self.producto, 2, 60000), (self.sobre, 24, 2500)], self.admin
        )
        self.assertEqual(recepcion.total, 2 * 60000 + 24 * 2500)
        self.sobre.refresh_from_db()
        self.assertEqual((self.sobre.stock, self.sobre.costo_promedio), (24, 2500))
        movimiento = self.sobre.movimientos.get()
        self.assertEqual((movimiento.tipo, movimiento.referencia), (Tipo.RECEPCION, recepcion.folio))

    def test_no_se_ingresa_dos_veces_la_misma_factura(self):
        from .recepciones import RecepcionError, registrar_recepcion
        registrar_recepcion(self.proveedor, "F-1", self.hoy, [(self.sobre, 1, 2500)], self.admin)
        with self.assertRaises(RecepcionError):
            registrar_recepcion(self.proveedor, "f-1", self.hoy, [(self.sobre, 1, 2500)], self.admin)
        self.sobre.refresh_from_db()
        self.assertEqual(self.sobre.stock, 1)

    def test_todo_o_nada(self):
        from .recepciones import RecepcionError, registrar_recepcion
        self.sobre.activo = False
        self.sobre.save()
        with self.assertRaises(RecepcionError):
            registrar_recepcion(self.proveedor, "F-2", self.hoy, [(self.producto, 1, 5), (self.sobre, 1, 5)], self.admin)
        self.producto.refresh_from_db()
        self.assertEqual(self.producto.stock, 0)

    def test_vista_crea_recepcion_y_es_solo_del_administrador(self):
        url = reverse("inventario:crear_recepcion")
        self.client.force_login(self.vendedor)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.admin)
        respuesta = self.client.post(url, self.lineas_post([(self.sobre, 12, 2500)]))
        self.assertEqual(respuesta.status_code, 302)
        self.sobre.refresh_from_db()
        self.assertEqual(self.sobre.stock, 12)
        self.assertContains(self.client.get(respuesta.url), "F-100")

    def test_vista_rechaza_linea_incompleta_y_fecha_futura(self):
        from datetime import timedelta
        self.client.force_login(self.admin)
        datos = self.lineas_post([(self.sobre, 12, 2500)], **{"lineas-1-producto": self.producto.pk})
        datos["fecha_documento"] = (self.hoy + timedelta(days=3)).isoformat()
        respuesta = self.client.post(reverse("inventario:crear_recepcion"), datos)
        self.assertContains(respuesta, "Completa producto, cantidad y costo")
        self.assertContains(respuesta, "no puede ser futura")
        self.assertEqual(self.sobre.movimientos.count(), 0)

    def test_rut_de_proveedor(self):
        from .forms import ProveedorForm
        form = ProveedorForm({"nombre": "Otra", "rut": "76086428-5"})
        self.assertFalse(form.is_valid())  # ya existe (se normaliza a 76.086.428-5)
        form = ProveedorForm({"nombre": "Otra", "rut": "12.345.678-9"})
        self.assertIn("dígito verificador", str(form.errors))
        form = ProveedorForm({"nombre": "Otra", "rut": "11111111-1"})
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["rut"], "11.111.111-1")

    def test_rut_solo_se_corrige_sin_recepciones(self):
        from .recepciones import registrar_recepcion

        url = reverse("inventario:editar_proveedor", args=[self.proveedor.pk])
        self.client.force_login(self.admin)
        self.client.post(url, {"nombre": "Distribuidora", "rut": "11.111.111-1"})
        self.proveedor.refresh_from_db()
        self.assertEqual(self.proveedor.rut, "11.111.111-1")  # sin recepciones: se corrige

        registrar_recepcion(self.proveedor, "F-1", self.hoy, [(self.sobre, 1, 2500)], self.admin)
        formulario = self.client.get(url)
        self.assertContains(formulario, "ya tiene recepciones registradas")
        self.assertTrue(formulario.context["form"].fields["rut"].disabled)
        self.client.post(url, {"nombre": "Distribuidora Sur", "rut": "76.086.428-5"})
        self.proveedor.refresh_from_db()
        self.assertEqual((self.proveedor.nombre, self.proveedor.rut), ("Distribuidora Sur", "11.111.111-1"))


class KardexTests(DatosBase):
    def test_saldo_y_exportacion(self):
        registrar_movimiento(self.producto, Tipo.ENTRADA, 5, self.admin, costo_unitario=60000)
        registrar_movimiento(self.producto, Tipo.SALIDA, 2, self.admin, "Golpe", causa=MovimientoStock.Causa.MERMA)
        url = reverse("inventario:kardex_producto", args=[self.producto.pk])
        self.client.force_login(self.vendedor)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.admin)
        respuesta = self.client.get(url)
        self.assertContains(respuesta, "Merma o daño")
        self.assertEqual((respuesta.context["entradas"], respuesta.context["salidas"]), (5, 2))
        libro = load_workbook(BytesIO(self.client.get(url, {"exportar": 1}).content))
        filas = list(libro["Kardex"].iter_rows(min_row=FILA_ENCABEZADO + 1, values_only=True))
        self.assertEqual([(f[4], f[5], f[6]) for f in filas], [(5, None, 5), (None, 2, 3), (5, 2, None)])
        self.assertEqual(filas[-1][0], "TOTAL")  # suma de entradas y salidas
        self.assertIn("Kardex de", libro["Kardex"]["A1"].value)

    def test_kardex_de_carta(self):
        registrar_movimiento(self.stock_nm, Tipo.ENTRADA, 1, self.admin)
        self.client.force_login(self.admin)
        respuesta = self.client.get(reverse("inventario:kardex_carta", args=[self.stock_nm.pk]))
        self.assertContains(respuesta, "Sin costo registrado")


class CodigoBarrasTests(DatosBase):
    CODIGO = "4549660894254"

    def datos(self, codigo):
        return {"nombre": "Booster Box GD01", "categoria": self.categoria.pk, "expansion": self.expansion.pk,
                "codigo_barras": codigo, "precio": 89990, "stock_minimo": 2, "stock_critico": 1}

    def test_valida_digito_de_control_y_unico(self):
        self.assertFalse(ProductoForm(self.datos("4549660894255"), instance=self.producto).is_valid())
        self.assertFalse(ProductoForm(self.datos("12345"), instance=self.producto).is_valid())
        form = ProductoForm(self.datos(self.CODIGO), instance=self.producto)
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        otro = Producto.objects.create(nombre="Otro", categoria=self.categoria, precio=1000)
        self.assertIn("ya está asignado", str(ProductoForm(self.datos(self.CODIGO), instance=otro).errors))
        form = ProductoForm({**self.datos(""), "nombre": "Otro"}, instance=otro)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertIsNone(form.cleaned_data["codigo_barras"])  # vacío = NULL, no choca con el UNIQUE

    def test_escanear_en_el_pos(self):
        self.producto.codigo_barras = self.CODIGO
        self.producto.save()
        registrar_movimiento(self.producto, Tipo.ENTRADA, 2, self.admin)
        self.client.force_login(self.vendedor)
        respuesta = self.client.get(reverse("ventas:pos"), {"busqueda": self.CODIGO})
        self.assertEqual(respuesta.context["escaneado"], self.producto)
        self.assertEqual(list(respuesta.context["productos"]), [self.producto])

    def test_buscar_por_codigo_en_inventario_y_panel(self):
        self.producto.codigo_barras = self.CODIGO
        self.producto.save()
        self.client.force_login(self.admin)
        respuesta = self.client.get(reverse("inventario:lista_productos"), {"busqueda": self.CODIGO})
        self.assertContains(respuesta, "Booster Box GD01")
        respuesta = self.client.get(reverse("gestion:buscar"), {"q": self.CODIGO})
        self.assertEqual(respuesta.context["productos"], [self.producto])


class ExpansionCategoriaBloqueoTests(DatosBase):
    """Retroalimentación 04-12: expansiones y categorías desactivables bloquean la venta."""

    def setUp(self):
        super().setUp()
        from datetime import timedelta

        from django.utils import timezone
        self.manana = timezone.localdate() + timedelta(days=1)
        self.sobre = Producto.objects.create(
            nombre="Sobre GD01", categoria=self.categoria, expansion=self.expansion, precio=4000
        )
        registrar_movimiento(self.sobre, Tipo.ENTRADA, 5, self.admin)
        registrar_movimiento(self.stock_nm, Tipo.ENTRADA, 2, self.admin)

    def vendibles(self):
        from inventario.models import productos_vendibles, stocks_vendibles
        return set(productos_vendibles()), set(stocks_vendibles())

    def test_expansion_desactivada_bloquea_cartas_y_productos(self):
        self.assertEqual(self.vendibles(), ({self.sobre, self.producto}, {self.stock_nm}))
        self.client.force_login(self.admin)
        self.client.post(reverse("inventario:cambiar_estado_expansion", args=[self.expansion.pk]), {"activar": "0"})
        self.expansion.refresh_from_db()
        self.assertTrue(self.expansion.bloqueada)
        productos, cartas = self.vendibles()
        self.assertNotIn(self.sobre, productos)
        self.assertEqual(cartas, set())
        self.assertFalse(self.carta.vendible)
        # Sigue en el inventario, marcada
        self.assertContains(self.client.get(reverse("inventario:lista_cartas")), "Expansión desactivada")
        # No se ofrece al crear cartas nuevas
        from inventario.forms import CartaForm
        self.assertNotIn(self.expansion, CartaForm().fields["expansion"].queryset)
        # El POS no la encuentra
        self.client.force_login(self.vendedor)
        respuesta = self.client.get(reverse("ventas:pos"), {"busqueda": "GD01"})
        self.assertEqual(list(respuesta.context["cartas"]), [])

    def test_expansion_proximamente_por_fecha(self):
        self.expansion.fecha_lanzamiento = self.manana
        self.expansion.save()
        self.assertEqual(self.expansion.estado, "Próximamente")
        self.assertNotIn(self.stock_nm, self.vendibles()[1])
        # Sí se pueden cargar cartas de una expansión «Próximamente»
        from inventario.forms import CartaForm
        self.assertIn(self.expansion, CartaForm().fields["expansion"].queryset)
        respuesta = self.client.get(reverse("tienda:detalle_carta", args=[self.carta.pk]))
        self.assertContains(respuesta, "Próximamente")

    def test_categoria_desactivada_bloquea_sus_productos(self):
        self.client.force_login(self.admin)
        self.client.post(reverse("inventario:cambiar_estado_categoria", args=[self.categoria.pk]), {"activar": "0"})
        productos, cartas = self.vendibles()
        self.assertEqual(productos, set())
        self.assertEqual(cartas, {self.stock_nm})
        self.assertEqual(self.client.get(reverse("tienda:detalle_producto", args=[self.sobre.pk])).status_code, 404)
        self.assertContains(self.client.get(reverse("inventario:lista_productos")), "Categoría inactiva")


class HistorialMovimientosTests(DatosBase):
    """Retroalimentación 04-12: filtros del historial de movimientos y exportación."""

    def test_filtros_y_exportacion(self):
        registrar_movimiento(self.producto, Tipo.ENTRADA, 5, self.admin, "Llegada")
        registrar_movimiento(self.producto, Tipo.SALIDA, 1, self.vendedor, "Caja rota", causa=MovimientoStock.Causa.MERMA)
        registrar_movimiento(self.stock_nm, Tipo.ENTRADA, 2, self.vendedor, "Compra")
        self.client.force_login(self.admin)
        url = reverse("inventario:lista_movimientos")
        self.assertEqual(self.client.get(url, {"causa": "MERMA"}).context["pagina"].paginator.count, 1)
        self.assertEqual(self.client.get(url, {"usuario": self.vendedor.pk}).context["pagina"].paginator.count, 2)
        self.assertEqual(self.client.get(url, {"busqueda": self.carta.codigo}).context["pagina"].paginator.count, 1)
        self.assertEqual(self.client.get(url, {"desde": "2099-01-01"}).context["pagina"].paginator.count, 0)
        libro = load_workbook(BytesIO(self.client.get(url, {"usuario": self.vendedor.pk, "exportar": 1}).content))
        self.assertEqual(libro["Movimientos"].max_row, FILA_ENCABEZADO + 2)  # título, encabezado y 2 filas

    def test_costo_sugerido_en_la_recepcion(self):
        from .forms import LineaRecepcionForm, ultimos_costos
        from .models import Proveedor
        from .recepciones import registrar_recepcion
        from datetime import date
        proveedor = Proveedor.objects.create(nombre="Distribuidora", rut="76.086.428-5")
        registrar_recepcion(proveedor, "F-1", date.today(), [(self.producto, 2, 61000)], self.admin)
        self.assertEqual(ultimos_costos(), {self.producto.pk: 61000})
        html = str(LineaRecepcionForm(costos=ultimos_costos())["producto"])
        self.assertIn('data-costo="61000"', html)

    def test_sin_recepciones_propone_el_costo_promedio(self):
        from .forms import ultimos_costos
        self.assertNotIn(self.producto.pk, ultimos_costos())  # nunca tuvo costo: no se propone nada
        registrar_movimiento(self.producto, MovimientoStock.Tipo.ENTRADA, 2, self.admin, costo_unitario=40000)
        self.assertEqual(ultimos_costos()[self.producto.pk], 40000)
