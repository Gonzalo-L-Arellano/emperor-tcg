from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from cuentas.models import Usuario
from inventario.models import Carta, Expansion, MovimientoStock, StockCarta
from inventario.stock import registrar_movimiento
from torneos.models import Torneo
from torneos.servicios import crear_torneo, suspender_torneo
from config.formularios import TelefonoField
from config.pruebas import abrir_caja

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
        gundam, _ = self.crear_carta("GD01-001", "Gundam", [("NM", 15000, 1), ("LP", 12000, 2)])
        respuesta = self.client.get(reverse("inicio"))
        carta = respuesta.context["cartas"][0]
        self.assertEqual((carta.precio_desde, carta.stock_total, carta.estados_disponibles), (12000, 3, 2))
        self.assertContains(respuesta, reverse("tienda:detalle_carta", args=[gundam.pk]))
        self.assertContains(respuesta, "$12.000")

    def test_estado_sin_stock_no_cuenta_para_el_precio(self):
        self.crear_carta("GD01-001", "Gundam", [("NM", 15000, 1), ("LP", 12000, 0)])
        carta = self.client.get(reverse("inicio")).context["cartas"][0]
        self.assertEqual((carta.precio_desde, carta.stock_total, carta.estados_disponibles), (15000, 1, 1))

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
    """En la tienda pública el personal ve un acceso al panel; clientes y visitantes no."""

    def test_vendedor_ve_acceso_al_panel(self):
        Usuario.objects.create_user("vendedor1", password=CLAVE, rol=Usuario.Rol.VENDEDOR)
        self.client.login(username="vendedor1", password=CLAVE)
        respuesta = self.client.get(reverse("inicio"))
        self.assertContains(respuesta, reverse("gestion:inicio"))
        self.assertNotContains(respuesta, 'aria-label="Menú de gestión"')  # la tienda no muestra el menú lateral

    def test_cliente_y_anonimo_no_ven_acceso_al_panel(self):
        respuesta = self.client.get(reverse("inicio"))
        self.assertNotContains(respuesta, reverse("gestion:inicio"))

        Usuario.objects.create_user("cliente1", password=CLAVE)
        self.client.login(username="cliente1", password=CLAVE)
        respuesta = self.client.get(reverse("inicio"))
        self.assertNotContains(respuesta, reverse("gestion:inicio"))
        self.assertContains(respuesta, reverse("ventas:mis_compras"))


# --- Sin pantallas de error en usos normales (valores raros en la URL, botones presionados dos veces) ---


class ErroresAmigablesTests(TestCase):
    def setUp(self):
        from compras.models import CartaBuscada, Cita, ItemCita
        from inventario.models import Categoria, Producto

        self.admin = Usuario.objects.create_user("admin1", password=CLAVE, rol=Usuario.Rol.ADMINISTRADOR)
        self.cliente = Usuario.objects.create_user("cliente1", "c@correo.cl", CLAVE)
        expansion = Expansion.objects.create(codigo="GD01", nombre="Newtype Rising")
        self.carta = Carta.objects.create(
            codigo="GD01-001", nombre="Gundam", expansion=expansion, rareza=Carta.Rareza.RARA, tipo=Carta.Tipo.UNIDAD
        )
        self.nm = StockCarta.objects.create(carta=self.carta, estado="NM", precio=10000)
        registrar_movimiento(self.nm, MovimientoStock.Tipo.ENTRADA, 3, self.admin)
        self.producto = Producto.objects.create(
            nombre="Sobre GD01", categoria=Categoria.objects.create(nombre="Sobres"), expansion=expansion, precio=4000
        )
        buscada = CartaBuscada.objects.create(
            carta=self.carta, cantidad=2, porcentaje=70, vigente_hasta=timezone.now() + timedelta(days=3), creada_por=self.admin
        )
        self.cita = Cita.objects.create(cliente=self.cliente, fecha_hora=timezone.now() + timedelta(days=1))
        ItemCita.objects.create(cita=self.cita, carta_buscada=buscada, cantidad=1)
        abrir_caja()  # sin caja abierta no se vende en el local

    def test_filtros_con_valores_raros_no_rompen_las_listas(self):
        self.client.force_login(self.admin)
        urls = [
            "/inventario/productos/?categoria=abc&expansion=x1",
            "/inventario/cartas/?expansion=abc",
            "/inventario/cartas/exportar/?expansion=abc",
            "/inventario/productos/exportar/?categoria=abc",
            "/inventario/qr/?expansion=abc",
            "/tienda/cartas/?expansion=abc&pagina=zz",
            "/tienda/sellado/?categoria=abc&expansion=abc",
            "/ventas/?desde=2026-13-45&hasta=abc",
            "/ventas/exportar/?desde=2026-02-30",
        ]
        for url in urls:
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_retorno_de_webpay_sin_datos_redirige(self):
        url = reverse("tienda:retorno_webpay")
        self.assertRedirects(self.client.get(url), reverse("inicio"))
        self.client.force_login(self.cliente)
        respuesta = self.client.get(url, {"token_ws": "no-existe"}, follow=True)
        self.assertRedirects(respuesta, reverse("ventas:mis_compras"))
        self.assertContains(respuesta, "No encontramos un pago en curso")
        self.assertRedirects(self.client.post(url, {"TBK_ORDEN_COMPRA": "V-999"}), reverse("ventas:mis_compras"))

    def test_carrito_con_botones_repetidos_o_cartas_que_ya_no_se_venden(self):
        from tienda.models import ItemCarrito

        self.client.force_login(self.cliente)
        self.client.post(reverse("tienda:agregar_carta", args=[self.nm.pk]), {"cantidad": 1})
        linea = ItemCarrito.objects.get()
        quitar = reverse("tienda:quitar_del_carrito", args=[linea.pk])
        self.assertRedirects(self.client.post(quitar), reverse("tienda:carrito"))
        self.assertRedirects(self.client.post(quitar), reverse("tienda:carrito"))  # segunda vez: nada que quitar
        respuesta = self.client.post(reverse("tienda:cambiar_cantidad", args=[linea.pk]), {"cantidad": 2}, follow=True)
        self.assertContains(respuesta, "ya no estaba en tu carrito")

        self.carta.pausar_venta(self.admin)
        respuesta = self.client.post(reverse("tienda:agregar_carta", args=[self.nm.pk]), {"cantidad": 1}, follow=True)
        self.assertRedirects(respuesta, reverse("tienda:detalle_carta", args=[self.carta.pk]))
        self.assertContains(respuesta, "Esta carta ya no está a la venta")
        self.producto.activo = False
        self.producto.save()
        respuesta = self.client.post(reverse("tienda:agregar_producto", args=[self.producto.pk]), {"cantidad": 1})
        self.assertRedirects(respuesta, reverse("tienda:catalogo_sellado"))

    def test_activar_y_desactivar_dos_veces_deja_el_estado_pedido(self):
        self.client.force_login(self.admin)
        pausar = reverse("inventario:pausar_venta_carta", args=[self.carta.pk])
        for _ in range(2):
            self.client.post(pausar, {"activar": "0", "motivo": "Subió de precio"})
        self.carta.refresh_from_db()
        self.assertFalse(self.carta.en_venta)
        baja = reverse("inventario:cambiar_estado_producto", args=[self.producto.pk])
        for _ in range(2):
            self.client.post(baja, {"activar": "0"})
        self.producto.refresh_from_db()
        self.assertFalse(self.producto.activo)

    def test_tasar_una_visita_ya_cerrada_y_reabrir_caja_dos_veces(self):
        from ventas.caja import cerrar_caja

        self.client.force_login(self.admin)
        self.cita.estado = "CANCELADA"
        self.cita.save()
        respuesta = self.client.get(reverse("compras:tasar", args=[self.cita.pk]), follow=True)
        self.assertRedirects(respuesta, reverse("compras:agenda"))
        self.assertContains(respuesta, "ya se cerró")

        cierre = cerrar_caja(self.admin, efectivo_contado=0)
        reabrir = reverse("ventas:reabrir_caja", args=[cierre.pk])
        self.assertRedirects(self.client.post(reabrir, {"motivo": "Prueba"}), reverse("ventas:caja"))
        respuesta = self.client.post(reabrir, {"motivo": "Prueba"}, follow=True)
        self.assertContains(respuesta, "La caja ya estaba abierta")

    def test_paginas_de_error_propias(self):
        respuesta = self.client.get("/no-existe/")
        self.assertEqual(respuesta.status_code, 404)
        self.assertTemplateUsed(respuesta, "404.html")
        self.assertContains(respuesta, "No encontramos esta página", status_code=404)
        from django.template.loader import render_to_string
        self.assertIn("Algo salió mal", render_to_string("500.html"))


class PaginasInformativasTests(TestCase):
    def test_guia_de_estados_y_como_vender(self):
        guia = self.client.get(reverse("guia_estados"))
        self.assertContains(guia, "Lightly Played (LP)")
        como = self.client.get(reverse("compras:como_vender"))
        self.assertContains(como, "lunes a sábado, de 16:00 a 20:00")
        self.assertContains(como, "https://wa.me/56982653616")
        self.assertContains(self.client.get(reverse("compras:se_busca")), reverse("compras:como_vender"))

    def test_pie_con_horario_y_whatsapp(self):
        respuesta = self.client.get(reverse("inicio"))
        self.assertContains(respuesta, "Horario: 14:00 a 22:00")
        self.assertContains(respuesta, "WhatsApp +56 9 8265 3616")

    def test_vista_previa_al_compartir_una_carta(self):
        expansion = Expansion.objects.create(codigo="GD01", nombre="Newtype Rising")
        carta = Carta.objects.create(codigo="GD01-001", nombre="Gundam", expansion=expansion,
                                     rareza="LR", tipo="UNIDAD", color="AZUL", imagen="cartas/gundam.jpg")
        admin = Usuario.objects.create_user("admin1", password=CLAVE, rol=Usuario.Rol.ADMINISTRADOR)
        registrar_movimiento(StockCarta.objects.create(carta=carta, estado="NM", precio=9990), ENTRADA, 1, admin)
        with self.settings(SITIO_URL="https://emperortcg.cl"):
            respuesta = self.client.get(reverse("tienda:detalle_carta", args=[carta.pk]))
        self.assertContains(respuesta, '<meta property="og:title" content="Gundam · GD01-001">')
        self.assertContains(respuesta, '<meta property="og:image" content="https://emperortcg.cl/media/cartas/gundam.jpg">')
        self.assertContains(respuesta, "Disponible desde $9.990")


class ReducirImagenTests(TestCase):
    def foto(self, modo="RGB", formato="PNG", tamano=(2400, 3300)):
        from io import BytesIO

        from django.core.files.uploadedfile import SimpleUploadedFile
        from PIL import Image

        salida = BytesIO()
        Image.new(modo, tamano, "red").save(salida, formato)
        return SimpleUploadedFile(f"foto.{formato.lower()}", salida.getvalue(), f"image/{formato.lower()}")

    def test_achica_y_convierte_a_jpg(self):
        from PIL import Image

        from config.imagenes import reducir_imagen

        reducida = reducir_imagen(self.foto())
        self.assertEqual(reducida.name, "foto.jpg")
        self.assertEqual(Image.open(reducida).size, (582, 800))

    def test_mantiene_la_transparencia_en_png(self):
        from config.imagenes import reducir_imagen

        self.assertEqual(reducir_imagen(self.foto(modo="RGBA", tamano=(100, 100))).name, "foto.png")

    def test_el_formulario_de_carta_guarda_la_imagen_reducida(self):
        from inventario.forms import validar_imagen

        self.assertEqual(validar_imagen(self.foto()).name, "foto.jpg")


class ValidacionesAuditoriaTests(TestCase):
    """Validaciones agregadas en la auditoría de campos (30-11)."""

    def test_validadores_comunes(self):
        from django import forms

        from config import validadores as v

        self.assertEqual(v.validar_codigo_carta(" gd01-001 "), "GD01-001")
        self.assertEqual(v.validar_codigo_expansion("st01"), "ST01")
        self.assertEqual(v.normalizar_telefono("2 2345 6789"), "+56223456789")
        self.assertEqual(v.validar_texto("  Caja   dañada "), "Caja dañada")
        self.assertEqual(v.validar_documento("F-12345"), "F-12345")
        for funcion, valor in [
            (v.validar_codigo_carta, "GD01001"), (v.validar_codigo_expansion, "GD 01!"),
            (v.normalizar_telefono, "12345"), (v.validar_texto, "--"), (v.validar_documento, "factura"),
            (v.validar_id_bandai, "abc$%"),
        ]:
            with self.assertRaises(forms.ValidationError, msg=valor):
                funcion(valor)

    def test_formularios(self):
        from datetime import date

        from inventario.forms import CartaForm, ExpansionForm, ProveedorForm
        from ventas.forms import ConfirmarVentaForm

        self.assertIn("codigo", CartaForm({"codigo": "hola", "nombre": "Gundam"}).errors)
        self.assertIn("fecha_lanzamiento", ExpansionForm({"codigo": "GD09", "nombre": "Nueva", "fecha_lanzamiento": date(1999, 1, 1)}).errors)
        errores = ProveedorForm({"nombre": "Dist", "rut": "11.111.111-1", "contacto": "Juan 123", "telefono": "555"}).errors
        self.assertIn("contacto", errores)
        self.assertIn("telefono", errores)
        self.assertIn("cliente_nombre", ConfirmarVentaForm({"medio_pago": "EFECTIVO", "descuento": 0, "cliente_nombre": "R2-D2"}).errors)


class ValidacionDosCapasTests(TestCase):
    """Retroalimentación 04-12: mensajes propios en el servidor y reglas para el navegador."""

    def test_telefono_con_prefijo_del_pais_aparte(self):
        from django import forms

        from config.validadores import normalizar_telefono_pais, separar_telefono

        self.assertEqual(normalizar_telefono_pais("56", "9 1234 5678"), "+56912345678")
        self.assertEqual(normalizar_telefono_pais("54", "11 2345-6789"), "+541123456789")
        self.assertEqual(normalizar_telefono_pais("56", "+54 11 2345 6789"), "+541123456789")  # pegado completo
        self.assertEqual(normalizar_telefono_pais("56", "2 2345 6789", solo_celular=False), "+56223456789")
        self.assertEqual(normalizar_telefono_pais("56", ""), "")
        for codigo, numero in [("56", "2 2345 6789"), ("56", "12345"), ("54", "12a45678"), ("56", "9 1234 5678 9"),
                               ("56", "9abc12345"), ("54", "1234567890123")]:
            with self.assertRaises(forms.ValidationError):
                normalizar_telefono_pais(codigo, numero)
        self.assertEqual(separar_telefono("+541123456789"), ("54", "1123456789"))
        self.assertEqual(separar_telefono("+56912345678"), ("56", "912345678"))

        from cuentas.forms import RegistroClienteForm

        datos = {"username": "nuevo", "first_name": "Ana", "last_name": "Soto", "apellido_materno": "Rojas",
                 "email": "ana@correo.cl", "telefono_0": "54", "telefono_1": "11 2345 6789",
                 "password1": "clave-segura-123", "password2": "clave-segura-123", "acepta_privacidad": "on"}
        form = RegistroClienteForm(datos)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["telefono"], "+541123456789")
        self.assertIn('value="54" selected', str(RegistroClienteForm(initial={"telefono": "+541123456789"})["telefono"]))
        self.assertIn('maxlength="20"', str(RegistroClienteForm()["telefono"]))  # tope aunque no haya JavaScript

    def test_mensajes_propios_en_vez_de_los_de_django(self):
        from inventario.forms import MovimientoForm, ProductoForm

        form = MovimientoForm({"tipo": "ENTRADA", "cantidad": "abc"})
        form.is_valid()
        self.assertEqual(form.errors["cantidad"], ["Escribe un número entero, sin puntos, comas ni letras."])
        self.assertEqual(form.errors["motivo"], ["Completa este campo."])
        form = ProductoForm({"nombre": "x" * 300})
        form.is_valid()
        self.assertEqual(form.errors["nombre"], ["Máximo 250 caracteres (escribiste 300)."])

    def test_reglas_para_el_navegador(self):
        from cuentas.forms import RegistroClienteForm
        from inventario.forms import CartaForm, MovimientoForm, ProveedorForm

        registro = RegistroClienteForm()
        self.assertIsInstance(registro.fields["telefono"], TelefonoField)  # país aparte; lo valida el servidor
        self.assertTrue(registro.fields["telefono"].solo_celular)
        self.assertEqual(registro.fields["password1"].widget.attrs["data-validar"], "clave")
        self.assertIn("Debes aceptar", registro.fields["acepta_privacidad"].widget.attrs["data-mensaje-requerido"])
        proveedor = ProveedorForm()
        self.assertEqual(proveedor.fields["rut"].widget.attrs["data-validar"], "rut")
        self.assertFalse(proveedor.fields["telefono"].solo_celular)  # proveedores: fijo o celular
        self.assertEqual(CartaForm().fields["codigo"].widget.attrs["data-duplicado"], "carta")
        movimiento = MovimientoForm(permitir_ajuste=True)
        self.assertEqual(movimiento.fields["causa"].widget.attrs["data-mostrar-si"], "tipo=SALIDA")
        self.assertEqual(movimiento.fields["costo_unitario"].widget.attrs["data-mostrar-si"], "tipo=ENTRADA")

    def test_reglas_propias_de_contrasena(self):
        from django.contrib.auth.password_validation import validate_password
        from django.core.exceptions import ValidationError

        usuario = Usuario(username="gonzalo", first_name="Gonzalo", email="gonzalo@correo.cl")
        for clave, mensaje in [
            ("Ab1", "al menos 8 caracteres"), ("solo-letras", "una letra y un número"),
            ("Gonzalo-2026", "se parece demasiado"), ("password1", "muy común"),
        ]:
            with self.assertRaises(ValidationError) as error:
                validate_password(clave, usuario)
            self.assertIn(mensaje, " ".join(error.exception.messages))
        validate_password("Emperor-Tienda-2026", usuario)

    def test_aviso_de_duplicados(self):
        expansion = Expansion.objects.create(codigo="GD01", nombre="Newtype Rising")
        carta = Carta.objects.create(codigo="GD01-001", nombre="Gundam", expansion=expansion,
                                     rareza="LR", tipo="UNIDAD", color="AZUL")
        vendedor = Usuario.objects.create_user("vendedor1", password=CLAVE, rol=Usuario.Rol.VENDEDOR)
        url = reverse("inventario:verificar_duplicado")
        self.assertEqual(self.client.get(url, {"tipo": "carta", "valor": "GD01-001"}).status_code, 302)  # anónimo
        self.client.force_login(vendedor)
        datos = self.client.get(url, {"tipo": "carta", "valor": "gd01-001", "junto": "NORMAL"}).json()
        self.assertTrue(datos["existe"])
        self.assertIn(reverse("inventario:detalle_carta", args=[carta.pk]), datos["enlace"])
        self.assertFalse(self.client.get(url, {"tipo": "carta", "valor": "GD01-001", "junto": "PLUS"}).json()["existe"])
        self.assertFalse(self.client.get(url, {"tipo": "carta", "valor": "GD01-001", "excluir": carta.pk}).json()["existe"])


class ArchivosEstaticosTests(TestCase):
    def test_scripts_con_el_tipo_correcto(self):
        """Con nosniff, un .js servido como texto plano (pasa en algunos Windows) no se ejecuta."""
        import mimetypes

        self.assertEqual(mimetypes.guess_type("validaciones.js")[0], "text/javascript")
        self.assertEqual(mimetypes.guess_type("estilos.css")[0], "text/css")


class BusquedaYPaginacionTests(TestCase):
    """Retroalimentación: buscar sin importar tildes ni mayúsculas, y tablas paginadas con cantidad elegible."""

    def test_buscar_sin_tildes_ni_mayusculas_y_por_palabras(self):
        from config.busqueda import buscar

        jose = Usuario.objects.create_user("u1", first_name="José", last_name="Pérez Ñuñoa")
        Usuario.objects.create_user("u2", first_name="Josefa", last_name="Soto")
        todos = Usuario.objects.all()
        self.assertEqual(list(buscar(todos, "JOSE perez", "first_name", "last_name")), [jose])
        self.assertEqual(list(buscar(todos, "nunoa", "first_name", "last_name")), [jose])
        self.assertEqual(buscar(todos, "jos", "first_name").count(), 2)
        self.assertEqual(buscar(todos, "   ", "first_name").count(), 2)  # sin texto no filtra

    def test_paginar_con_cantidad_elegida_y_pagina_fuera_de_rango(self):
        from django.test import RequestFactory

        from config.paginacion import paginar

        lista = list(range(60))
        pagina = paginar(RequestFactory().get("/", {"por_pagina": "10", "pagina": "99"}), lista)
        self.assertEqual((pagina.number, len(pagina), pagina.paginator.per_page), (6, 10, 10))  # la última
        pagina = paginar(RequestFactory().get("/", {"por_pagina": "7"}), lista)  # no es una opción
        self.assertEqual(pagina.paginator.per_page, 25)

    def test_las_tablas_del_panel_estan_paginadas(self):
        admin = Usuario.objects.create_user("admin1", rol=Usuario.Rol.ADMINISTRADOR)
        self.client.force_login(admin)
        for nombre in ["ventas:lista_ventas", "gestion:clientes", "inventario:lista_cartas", "inventario:lista_productos",
                       "inventario:lista_movimientos", "compras:lista_compras", "compras:agenda", "gestion:torneos",
                       "inventario:historial_precios", "ventas:lista_cierres", "ventas:reembolsos", "ventas:retiros"]:
            respuesta = self.client.get(reverse(nombre), {"por_pagina": 50})
            self.assertEqual(respuesta.context["pagina"].paginator.per_page, 50, nombre)


class SesionCerradaYBotonAtrasTests(TestCase):
    """Después de cerrar sesión, «Atrás» no debe mostrar una copia guardada de la cuenta."""

    def test_paginas_con_sesion_no_se_guardan_en_el_navegador(self):
        usuario = Usuario.objects.create_user("cliente_atras", "atras@example.com", "Clave-12345")
        publica = self.client.get(reverse("tienda:catalogo_cartas"))
        self.assertNotIn("no-store", publica.get("Cache-Control", ""))  # sin sesión: la tienda se guarda normal

        self.client.force_login(usuario)
        respuesta = self.client.get(reverse("tienda:catalogo_cartas"))
        self.assertIn("no-store", respuesta["Cache-Control"])
        self.assertContains(respuesta, 'data-sesion="1"')

        self.client.post(reverse("cuentas:logout"))
        perfil = self.client.get(reverse("cuentas:perfil"))
        self.assertRedirects(perfil, f"{reverse('cuentas:login')}?next={reverse('cuentas:perfil')}",
                             fetch_redirect_response=False)
