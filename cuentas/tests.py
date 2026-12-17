import re
from unittest.mock import patch

from django.core import mail
from django.core.cache import cache
from django import forms
from django.test import TestCase
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from inventario.models import Categoria, MovimientoStock, Producto
from inventario.stock import registrar_movimiento
from ventas.models import Venta
from ventas.servicios import crear_venta

from .models import Usuario
from config.pruebas import abrir_caja


class UsuarioTests(TestCase):
    def test_usuario_nuevo_es_cliente_por_defecto(self):
        usuario = Usuario.objects.create_user(username="cliente1", password="clave-segura-123")
        self.assertEqual(usuario.rol, Usuario.Rol.CLIENTE)
        self.assertTrue(usuario.es_cliente)

    def test_superusuario_es_administrador(self):
        admin = Usuario.objects.create_superuser(username="admin1", password="clave-segura-123")
        self.assertEqual(admin.rol, Usuario.Rol.ADMINISTRADOR)
        self.assertTrue(admin.es_administrador)


class InicioTests(TestCase):
    def test_pagina_de_inicio_carga(self):
        respuesta = self.client.get(reverse("inicio"))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Emperor TCG")


CLAVE = "clave-segura-123"


def crear_usuario(username, rol=Usuario.Rol.CLIENTE, **extra):
    return Usuario.objects.create_user(
        username=username, password=CLAVE, email=f"{username}@correo.cl", rol=rol, **extra
    )


class SesionTests(TestCase):
    def test_login_correcto(self):
        crear_usuario("cliente1")
        respuesta = self.client.post(reverse("cuentas:login"), {"username": "cliente1", "password": CLAVE})
        self.assertRedirects(respuesta, reverse("inicio"))
        self.assertIn("_auth_user_id", self.client.session)

    def test_login_con_clave_incorrecta_falla(self):
        crear_usuario("cliente1")
        respuesta = self.client.post(reverse("cuentas:login"), {"username": "cliente1", "password": "otra"})
        self.assertEqual(respuesta.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_logout_solo_por_post(self):
        self.client.force_login(crear_usuario("cliente1"))
        self.assertEqual(self.client.get(reverse("cuentas:logout")).status_code, 405)
        self.client.post(reverse("cuentas:logout"))
        self.assertNotIn("_auth_user_id", self.client.session)


class RegistroTests(TestCase):
    def datos(self, **cambios):
        datos = {
            "username": "nuevo",
            "first_name": "Ana",
            "last_name": "Pérez", "apellido_materno": "Rojas",
            "email": "ana@correo.cl",
            "telefono": "912345678",
            "password1": "Gundam-clave-2026",
            "password2": "Gundam-clave-2026",
            "acepta_privacidad": "on",
        }
        datos.update(cambios)
        return datos

    def test_registro_exige_aceptar_la_privacidad_y_guarda_la_fecha(self):
        datos = self.datos()
        del datos["acepta_privacidad"]
        respuesta = self.client.post(reverse("cuentas:registro"), datos)
        self.assertContains(respuesta, "Debes aceptar la política de privacidad")
        self.assertFalse(Usuario.objects.filter(username="nuevo").exists())

        self.client.post(reverse("cuentas:registro"), self.datos())
        self.assertIsNotNone(Usuario.objects.get(username="nuevo").fecha_acepta_privacidad)

    def test_registro_crea_cliente_e_inicia_sesion(self):
        respuesta = self.client.post(reverse("cuentas:registro"), self.datos())
        self.assertRedirects(respuesta, reverse("inicio"))
        usuario = Usuario.objects.get(username="nuevo")
        self.assertEqual(usuario.rol, Usuario.Rol.CLIENTE)
        self.assertEqual(int(self.client.session["_auth_user_id"]), usuario.pk)

    def test_registro_ignora_rol_enviado(self):
        self.client.post(reverse("cuentas:registro"), self.datos(rol=Usuario.Rol.ADMINISTRADOR))
        self.assertEqual(Usuario.objects.get(username="nuevo").rol, Usuario.Rol.CLIENTE)

    def test_registro_rechaza_email_repetido(self):
        Usuario.objects.create_user(username="otro", password=CLAVE, email="ANA@correo.cl")
        respuesta = self.client.post(reverse("cuentas:registro"), self.datos())
        self.assertEqual(respuesta.status_code, 200)
        self.assertFalse(Usuario.objects.filter(username="nuevo").exists())


class PerfilTests(TestCase):
    def test_perfil_requiere_login(self):
        respuesta = self.client.get(reverse("cuentas:perfil"))
        self.assertRedirects(respuesta, f"{reverse('cuentas:login')}?next={reverse('cuentas:perfil')}")

    def test_editar_perfil_modifica_solo_al_usuario_de_la_sesion(self):
        usuario = crear_usuario("cliente1")
        otro = crear_usuario("cliente2")
        self.client.force_login(usuario)
        self.client.post(
            reverse("cuentas:editar_perfil"),
            {"first_name": "Nuevo", "last_name": "Nombre", "apellido_materno": "Rojas", "email": "nuevo@correo.cl", "telefono": "9 1234 5678"},
        )
        usuario.refresh_from_db()
        otro.refresh_from_db()
        self.assertEqual(usuario.first_name, "Nuevo")
        self.assertEqual(otro.first_name, "")

    def test_editar_perfil_no_permite_cambiar_rol(self):
        usuario = crear_usuario("cliente1")
        self.client.force_login(usuario)
        self.client.post(
            reverse("cuentas:editar_perfil"),
            {"first_name": "A", "last_name": "B", "apellido_materno": "Rojas", "email": "cliente1@correo.cl", "rol": Usuario.Rol.ADMINISTRADOR},
        )
        usuario.refresh_from_db()
        self.assertEqual(usuario.rol, Usuario.Rol.CLIENTE)


class GestionVendedoresTests(TestCase):
    def setUp(self):
        self.admin = crear_usuario("admin1", rol=Usuario.Rol.ADMINISTRADOR)
        self.vendedor = crear_usuario("vendedor1", rol=Usuario.Rol.VENDEDOR)
        self.cliente = crear_usuario("cliente1")

    def test_anonimo_es_redirigido_al_login(self):
        respuesta = self.client.get(reverse("cuentas:vendedores"))
        self.assertEqual(respuesta.status_code, 302)
        self.assertTrue(respuesta.url.startswith(reverse("cuentas:login")))

    def test_cliente_y_vendedor_no_tienen_acceso(self):
        for usuario in (self.cliente, self.vendedor):
            self.client.force_login(usuario)
            self.assertEqual(self.client.get(reverse("cuentas:vendedores")).status_code, 403)
            self.assertEqual(self.client.get(reverse("cuentas:crear_vendedor")).status_code, 403)

    def test_admin_ve_listado_solo_de_vendedores(self):
        self.client.force_login(self.admin)
        respuesta = self.client.get(reverse("cuentas:vendedores"))
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(list(respuesta.context["vendedores"]), [self.vendedor])

    def test_admin_crea_vendedor(self):
        self.client.force_login(self.admin)
        respuesta = self.client.post(
            reverse("cuentas:crear_vendedor"),
            {
                "username": "vendedor2",
                "first_name": "Vale", "last_name": "Rojas", "apellido_materno": "Muñoz",
                "email": "v2@correo.cl",
                "password1": "Gundam-clave-2026",
                "password2": "Gundam-clave-2026",
                "rol": Usuario.Rol.ADMINISTRADOR,
            },
        )
        self.assertRedirects(respuesta, reverse("cuentas:vendedores"))
        self.assertEqual(Usuario.objects.get(username="vendedor2").rol, Usuario.Rol.VENDEDOR)

    def test_admin_edita_vendedor(self):
        self.client.force_login(self.admin)
        self.client.post(
            reverse("cuentas:editar_vendedor", args=[self.vendedor.pk]),
            {"first_name": "Luis", "last_name": "Soto", "apellido_materno": "Rojas", "email": "vendedor1@correo.cl", "telefono": ""},
        )
        self.vendedor.refresh_from_db()
        self.assertEqual(self.vendedor.first_name, "Luis")

    def test_no_se_puede_gestionar_un_usuario_que_no_es_vendedor(self):
        self.client.force_login(self.admin)
        for usuario in (self.cliente, self.admin):
            self.assertEqual(
                self.client.get(reverse("cuentas:editar_vendedor", args=[usuario.pk])).status_code, 404
            )
            self.assertEqual(
                self.client.post(reverse("cuentas:cambiar_estado_vendedor", args=[usuario.pk])).status_code, 404
            )

    def test_cambiar_estado_solo_por_post(self):
        self.client.force_login(self.admin)
        url = reverse("cuentas:cambiar_estado_vendedor", args=[self.vendedor.pk])
        self.assertEqual(self.client.get(url).status_code, 405)
        self.vendedor.refresh_from_db()
        self.assertTrue(self.vendedor.is_active)

    def test_vendedor_desactivado_no_puede_ingresar_y_se_puede_reactivar(self):
        self.client.force_login(self.admin)
        url = reverse("cuentas:cambiar_estado_vendedor", args=[self.vendedor.pk])
        self.client.post(url)
        self.vendedor.refresh_from_db()
        self.assertFalse(self.vendedor.is_active)

        self.client.logout()
        self.assertFalse(self.client.login(username="vendedor1", password=CLAVE))

        self.client.force_login(self.admin)
        self.client.post(url)
        self.vendedor.refresh_from_db()
        self.assertTrue(self.vendedor.is_active)


class PerfilActividadTests(TestCase):
    """El perfil muestra la actividad propia: el personal sus ventas y movimientos, el cliente sus compras."""

    def setUp(self):
        self.admin = crear_usuario("admin1", Usuario.Rol.ADMINISTRADOR)
        self.vendedor = crear_usuario("vendedor1", Usuario.Rol.VENDEDOR)
        self.cliente = crear_usuario("cliente1")
        categoria = Categoria.objects.create(nombre="Booster Pack")
        self.sobre = Producto.objects.create(nombre="Sobre GD01", categoria=categoria, precio=5000)
        registrar_movimiento(self.sobre, MovimientoStock.Tipo.ENTRADA, 10, self.admin, "Compra a distribuidor")
        abrir_caja()  # sin caja abierta no se vende en el local

    def vender(self, vendedor, cantidad, cliente=None):
        return crear_venta(
            [(self.sobre, cantidad)], vendedor, canal=Venta.Canal.POS, medio_pago=Venta.MedioPago.EFECTIVO,
            cliente=cliente,
        )

    def test_vendedor_ve_solo_sus_ventas(self):
        self.vender(self.vendedor, 2)
        self.vender(self.admin, 1)
        self.client.force_login(self.vendedor)
        actividad = self.client.get(reverse("cuentas:perfil")).context["actividad"]
        self.assertEqual((actividad["ventas_hoy"], actividad["monto_hoy"]), (1, 10000))
        self.assertEqual((actividad["ventas_mes"], actividad["monto_mes"]), (1, 10000))
        self.assertEqual(len(actividad["ultimas_ventas"]), 1)

    def test_administrador_ve_sus_movimientos(self):
        self.client.force_login(self.admin)
        actividad = self.client.get(reverse("cuentas:perfil")).context["actividad"]
        self.assertEqual([m.motivo for m in actividad["ultimos_movimientos"]], ["Compra a distribuidor"])

    def test_cliente_ve_sus_compras(self):
        self.vender(self.vendedor, 3, cliente=self.cliente)
        self.client.force_login(self.cliente)
        respuesta = self.client.get(reverse("cuentas:perfil"))
        self.assertNotIn("actividad", respuesta.context)
        resumen = respuesta.context["resumen"]
        self.assertEqual((resumen["compras"], resumen["monto_compras"], resumen["listas_para_retiro"]), (1, 15000, 0))


class DatosDemoTests(TestCase):
    def test_carga_datos_y_no_se_repite(self):
        from io import StringIO

        from django.core.management import CommandError, call_command

        from inventario.catalogo import leer_catalogo
        from inventario.models import Carta, HistorialPrecio

        call_command("cargar_datos_demo", stdout=StringIO())
        self.assertTrue(Usuario.objects.filter(username="admin", rol=Usuario.Rol.ADMINISTRADOR).exists())
        self.assertTrue(Venta.objects.filter(estado=Venta.Estado.PAGADA, canal=Venta.Canal.WEB).exists())
        # Las cartas son las del catálogo real, con su nombre oficial
        self.assertEqual(Carta.objects.count(), len(leer_catalogo()))
        self.assertEqual(Carta.objects.get(codigo="GD01-010", variante="NORMAL").nombre, "Unicorn Gundam 02 Banshee")
        barbatos = Carta.objects.get(codigo="GD02-054", variante="NORMAL")
        self.assertEqual(barbatos.stocks.get(estado="NM").precio, 30990)  # el precio de hoy es el del catálogo
        self.assertEqual(HistorialPrecio.objects.filter(stock_carta__carta=barbatos, stock_carta__estado="NM").count(), 3)
        self.assertFalse(Usuario.objects.filter(rol=Usuario.Rol.CLIENTE).exclude(email__endswith="@example.com").exists())
        with self.assertRaises(CommandError):
            call_command("cargar_datos_demo", stdout=StringIO())


class RecuperarClaveTests(TestCase):
    def setUp(self):
        self.usuario = Usuario.objects.create_user("cliente1", "cliente@correo.cl", "clave-antigua-123")
        self.url = reverse("cuentas:recuperar_clave")

    def test_envia_enlace_y_permite_cambiar_la_clave(self):
        respuesta = self.client.post(self.url, {"email": "CLIENTE@correo.cl"})
        self.assertRedirects(respuesta, reverse("cuentas:recuperar_enviado"))
        self.assertEqual(len(mail.outbox), 1)
        cuerpo = mail.outbox[0].body
        self.assertIn("cliente1", cuerpo)
        enlace = re.search(r"http://testserver(/cuentas/recuperar/\S+/\S+/)", cuerpo).group(1)

        formulario = self.client.get(enlace, follow=True)  # Django redirige a una URL sin el token
        self.assertContains(formulario, "Crea tu nueva contraseña")
        respuesta = self.client.post(
            formulario.redirect_chain[-1][0], {"new_password1": "clave-nueva-456", "new_password2": "clave-nueva-456"}
        )
        self.assertRedirects(respuesta, reverse("cuentas:clave_restablecida"))
        self.assertTrue(self.client.login(username="cliente1", password="clave-nueva-456"))

        self.client.logout()
        self.assertContains(self.client.get(enlace, follow=True), "El enlace ya no sirve")  # se usa una vez

    def test_no_revela_si_el_correo_existe(self):
        respuesta = self.client.post(self.url, {"email": "nadie@correo.cl"})
        self.assertRedirects(respuesta, reverse("cuentas:recuperar_enviado"))
        self.assertEqual(len(mail.outbox), 0)

    def test_usuario_desactivado_no_recibe_enlace(self):
        self.usuario.is_active = False
        self.usuario.save()
        self.client.post(self.url, {"email": "cliente@correo.cl"})
        self.assertEqual(len(mail.outbox), 0)

    def test_si_el_correo_falla_la_pagina_no_se_cae(self):
        with patch("config.correos.send_mail", side_effect=OSError("sin red")), self.assertLogs("config.correos", "ERROR"):
            respuesta = self.client.post(self.url, {"email": "cliente@correo.cl"})
        self.assertRedirects(respuesta, reverse("cuentas:recuperar_enviado"))

    def test_login_tiene_el_enlace(self):
        self.assertContains(self.client.get(reverse("cuentas:login")), self.url)


class PrivacidadTests(TestCase):
    def test_pagina_publica_y_enlazada(self):
        respuesta = self.client.get(reverse("privacidad"))
        self.assertContains(respuesta, "Política de privacidad")
        self.assertContains(respuesta, "Ley N° 21.719")
        self.assertContains(self.client.get(reverse("inicio")), reverse("privacidad"))
        self.assertContains(self.client.get(reverse("cuentas:registro")), reverse("privacidad"))

    def test_crear_vendedor_no_pide_aceptar(self):
        admin = Usuario.objects.create_user("admin1", password=CLAVE, rol=Usuario.Rol.ADMINISTRADOR)
        self.client.force_login(admin)
        self.client.post(reverse("cuentas:crear_vendedor"), {
            "username": "vende2", "first_name": "Vale", "last_name": "Rojas", "apellido_materno": "Rojas", "email": "vale@correo.cl",
            "telefono": "", "password1": "Gundam-clave-2026", "password2": "Gundam-clave-2026",
        })
        self.assertTrue(Usuario.objects.filter(username="vende2", rol=Usuario.Rol.VENDEDOR).exists())


class ValidacionesDatosPersonalesTests(TestCase):
    def test_celular_chileno_se_normaliza(self):
        from config.validadores import normalizar_celular

        for escrito in ["912345678", "9 1234 5678", "+56 9 1234 5678", "56912345678", "+56-9-1234-5678"]:
            self.assertEqual(normalizar_celular(escrito), "+56912345678", escrito)
        self.assertEqual(normalizar_celular(""), "")
        for malo in ["1", "812345678", "91234567", "9123456789", "+54912345678", "abc123456"]:
            with self.assertRaises(forms.ValidationError, msg=malo):
                normalizar_celular(malo)

    def test_nombre_solo_letras(self):
        from config.validadores import validar_nombre_persona

        for bueno in ["Ñuñoa", "José María", "O'Higgins", "Pérez-Cotapos", "  Ana   Luisa "]:
            validar_nombre_persona(bueno)
        self.assertEqual(validar_nombre_persona("  Ana   Luisa "), "Ana Luisa")
        for malo in ["Juan2", "<script>", "Ana_", "--", "Juan  - "]:
            with self.assertRaises(forms.ValidationError, msg=malo):
                validar_nombre_persona(malo)

    def test_registro_y_perfil_aplican_las_reglas(self):
        datos = {
            "username": "nuevo", "first_name": "Diego2", "last_name": "Muñoz", "apellido_materno": "Rojas", "email": "d@correo.cl",
            "telefono": "12345", "password1": "Gundam-clave-2026", "password2": "Gundam-clave-2026",
            "acepta_privacidad": "on",
        }
        respuesta = self.client.post(reverse("cuentas:registro"), datos)
        self.assertContains(respuesta, "solo puede tener letras")
        self.assertContains(respuesta, "celular chileno")
        datos.update(first_name="Diego", telefono="9 8765 4321")
        self.client.post(reverse("cuentas:registro"), datos)
        self.assertEqual(Usuario.objects.get(username="nuevo").telefono, "+56987654321")

        self.client.login(username="nuevo", password="Gundam-clave-2026")
        respuesta = self.client.post(
            reverse("cuentas:editar_perfil"),
            {"first_name": "Diego", "last_name": "M", "apellido_materno": "Rojas", "email": "d@correo.cl", "telefono": "+56 9 1111 2222"},
        )
        self.assertEqual(Usuario.objects.get(username="nuevo").telefono, "+56911112222")


class LimiteIntentosTests(TestCase):
    def setUp(self):
        cache.clear()
        crear_usuario("cliente1")
        self.url = reverse("cuentas:login")

    def tearDown(self):
        cache.clear()

    def fallar(self, veces, username="cliente1"):
        for _ in range(veces):
            self.client.post(self.url, {"username": username, "password": "otra"})

    def test_bloquea_tras_cinco_fallos_aunque_la_clave_sea_correcta(self):
        self.fallar(5)
        respuesta = self.client.post(self.url, {"username": "CLIENTE1", "password": CLAVE})
        self.assertContains(respuesta, "Demasiados intentos fallidos")
        self.assertNotIn("_auth_user_id", self.client.session)
        cache.clear()  # pasado el bloqueo
        self.client.post(self.url, {"username": "cliente1", "password": CLAVE})
        self.assertIn("_auth_user_id", self.client.session)

    def test_ingresar_bien_reinicia_la_cuenta(self):
        self.fallar(4)
        self.client.post(self.url, {"username": "cliente1", "password": CLAVE})
        self.client.post(reverse("cuentas:logout"))
        self.fallar(4)
        self.client.post(self.url, {"username": "cliente1", "password": CLAVE})
        self.assertIn("_auth_user_id", self.client.session)

    def test_bloqueo_por_ip_al_probar_muchos_usuarios(self):
        for i in range(20):
            self.fallar(1, username=f"inventado{i}")
        self.assertContains(self.client.post(self.url, {"username": "cliente1", "password": CLAVE}), "Demasiados intentos")


class VerificarCorreoTests(TestCase):
    def setUp(self):
        cache.clear()

    def registrar(self):
        datos = RegistroTests.datos(RegistroTests(), username="nuevo")
        with patch("config.correos.settings.SITIO_URL", "http://tienda.test"):
            self.client.post(reverse("cuentas:registro"), datos)
        return Usuario.objects.get(username="nuevo")

    def enlace(self):
        return re.search(r"http://tienda\.test(/cuentas/confirmar-correo/\S+/)", mail.outbox[-1].body).group(1)

    def test_registro_envia_enlace_y_al_abrirlo_queda_confirmado(self):
        usuario = self.registrar()
        self.assertFalse(usuario.email_verificado)
        self.assertEqual(mail.outbox[-1].to, ["ana@correo.cl"])
        enlace = self.enlace()
        self.client.get(enlace)
        usuario.refresh_from_db()
        self.assertTrue(usuario.email_verificado)
        # Usado una vez, el token deja de servir aunque se vuelva a abrir (no cambia nada)
        self.assertContains(self.client.get(enlace, follow=True), "ya estaba confirmado")

    def test_token_falso_o_de_otro_usuario_no_sirve(self):
        self.registrar()
        otro = crear_usuario("cliente9")
        enlace = self.enlace()
        uid_otro = urlsafe_base64_encode(force_bytes(otro.pk))
        falso = re.sub(r"confirmar-correo/[^/]+/", f"confirmar-correo/{uid_otro}/", enlace)
        self.client.get(falso)
        self.client.get("/cuentas/confirmar-correo/xx/yy/")
        otro.refresh_from_db()
        self.assertFalse(otro.email_verificado)

    def test_cambiar_el_correo_pide_confirmarlo_de_nuevo(self):
        usuario = crear_usuario("cliente1", email_verificado=True)
        self.client.force_login(usuario)
        datos = {"first_name": "Ana", "last_name": "Pérez", "apellido_materno": "Rojas", "email": "nuevo@correo.cl", "telefono": ""}
        self.client.post(reverse("cuentas:editar_perfil"), datos)
        usuario.refresh_from_db()
        self.assertFalse(usuario.email_verificado)
        self.assertEqual(mail.outbox[-1].to, ["nuevo@correo.cl"])

    def test_sin_confirmar_no_paga_ni_agenda_pero_navega(self):
        usuario = crear_usuario("cliente1")
        self.client.force_login(usuario)
        respuesta = self.client.post(reverse("tienda:pagar"))
        self.assertRedirects(respuesta, reverse("cuentas:verificacion_pendiente"))
        self.assertRedirects(self.client.get(reverse("compras:agendar")), reverse("cuentas:verificacion_pendiente"))
        self.assertContains(self.client.get(reverse("inicio")), "Confirma tu correo")

    def test_reenviar_enlace_maximo_uno_por_minuto(self):
        usuario = crear_usuario("cliente1")
        self.client.force_login(usuario)
        url = reverse("cuentas:verificacion_pendiente")
        self.client.post(url)
        self.client.post(url)
        self.assertEqual(len(mail.outbox), 1)

    def test_el_personal_queda_confirmado(self):
        self.assertTrue(crear_usuario("vend", rol=Usuario.Rol.VENDEDOR).email_verificado)
        self.assertFalse(crear_usuario("cli").email_verificado)


class LimiteIntentosProxyTests(TestCase):
    def setUp(self):
        cache.clear()

    def tearDown(self):
        cache.clear()

    def test_detras_de_un_proxy_no_bloquea_a_todos_por_la_ip(self):
        crear_usuario("cliente1")
        url = reverse("cuentas:login")
        with self.settings(DETRAS_DE_PROXY=True):
            for i in range(25):
                self.client.post(url, {"username": f"otro{i}", "password": "x"})
            self.client.post(url, {"username": "cliente1", "password": CLAVE})
        self.assertIn("_auth_user_id", self.client.session)


class RegistrosAjenosTests(TestCase):
    """RF-CU-20: un cliente que cambia el número en la dirección ve un aviso, no un error ni datos ajenos."""
    def setUp(self):
        super().setUp()
        abrir_caja()  # sin caja abierta no se vende en el local


    def test_compra_visita_y_pago_ajenos(self):
        dueno = crear_usuario("cliente1", email_verificado=True)
        otro = crear_usuario("cliente2", email_verificado=True)
        vendedor = crear_usuario("vendedor1", rol=Usuario.Rol.VENDEDOR)
        categoria = Categoria.objects.create(nombre="Sobres")
        producto = Producto.objects.create(nombre="Sobre", categoria=categoria, precio=4000)
        registrar_movimiento(producto, MovimientoStock.Tipo.ENTRADA, 5, vendedor)
        venta = crear_venta([(producto, 1)], vendedor, canal=Venta.Canal.POS,
                            medio_pago=Venta.MedioPago.EFECTIVO, cliente=dueno)
        self.client.force_login(otro)
        respuesta = self.client.get(reverse("ventas:detalle_compra", args=[venta.pk]), follow=True)
        self.assertRedirects(respuesta, reverse("ventas:mis_compras"))
        self.assertContains(respuesta, "No encontramos esa compra")
        self.assertNotContains(respuesta, venta.folio)
        respuesta = self.client.get(reverse("tienda:resultado_pago", args=[12345]), follow=True)
        self.assertContains(respuesta, "No encontramos ese pago")
        respuesta = self.client.post(reverse("compras:cancelar_mi_cita", args=[12345]), follow=True)
        self.assertRedirects(respuesta, reverse("compras:mis_citas"))
        self.assertContains(respuesta, "No encontramos esa visita")
        self.client.force_login(dueno)
        self.assertContains(self.client.get(reverse("ventas:detalle_compra", args=[venta.pk])), venta.folio)


class RetroalimentacionCuentasTests(TestCase):
    """Bloque 1 de la retroalimentación (04-12)."""

    def test_enlace_de_restablecer_invalido_no_da_error(self):
        respuesta = self.client.get(reverse("cuentas:restablecer_clave", args=["xx", "yy"]))
        self.assertEqual(respuesta.status_code, 200)

    def test_apellido_paterno_y_materno_obligatorios(self):
        usuario = crear_usuario("cliente1", first_name="Ana", last_name="Pérez", email_verificado=True)
        self.assertTrue(usuario.falta_apellido_materno)
        self.client.force_login(usuario)
        self.assertContains(self.client.get(reverse("cuentas:perfil")), "Falta tu apellido materno")
        datos = {"first_name": "Ana", "last_name": "Pérez", "email": "cliente1@correo.cl", "telefono": ""}
        respuesta = self.client.post(reverse("cuentas:editar_perfil"), datos)
        self.assertContains(respuesta, "Apellido materno")
        self.assertIn("apellido_materno", respuesta.context["form"].errors)
        self.client.post(reverse("cuentas:editar_perfil"), {**datos, "apellido_materno": "Soto"})
        usuario.refresh_from_db()
        self.assertEqual(usuario.get_full_name(), "Ana Pérez Soto")

    def setUp(self):
        cache.clear()

    def test_mensaje_al_cambiar_la_clave(self):
        usuario = crear_usuario("cliente1", email_verificado=True)
        self.client.force_login(usuario)
        respuesta = self.client.post(reverse("cuentas:cambiar_clave"), {
            "old_password": CLAVE, "new_password1": "Otra-Clave-Larga-2026", "new_password2": "Otra-Clave-Larga-2026",
        }, follow=True)
        self.assertContains(respuesta, "Tu contraseña fue cambiada")

    def test_vendedor_suspendido_ve_el_aviso_solo_con_la_clave_correcta(self):
        crear_usuario("vend1", rol=Usuario.Rol.VENDEDOR, is_active=False)
        url = reverse("cuentas:login")
        self.assertContains(self.client.post(url, {"username": "vend1", "password": CLAVE}), "Tu cuenta está suspendida")
        respuesta = self.client.post(url, {"username": "vend1", "password": "otra-clave"})
        self.assertNotContains(respuesta, "suspendida")

    def test_casilla_de_vendedor_de_confianza(self):
        admin = crear_usuario("admin1", rol=Usuario.Rol.ADMINISTRADOR)
        vendedor = crear_usuario("vend1", rol=Usuario.Rol.VENDEDOR, first_name="Ana", last_name="Pérez")
        self.client.force_login(admin)
        datos = {"first_name": "Ana", "last_name": "Pérez", "apellido_materno": "Rojas", "email": "vend1@correo.cl", "telefono": "",
                 "puede_imprimir_qr": "on"}
        self.client.post(reverse("cuentas:editar_vendedor", args=[vendedor.pk]), datos)
        vendedor = Usuario.objects.get(pk=vendedor.pk)
        self.assertTrue(vendedor.has_perm("inventario.imprimir_qr"))
        self.assertContains(self.client.get(reverse("cuentas:vendedores")), "Puede imprimir")
        del datos["puede_imprimir_qr"]
        self.client.post(reverse("cuentas:editar_vendedor", args=[vendedor.pk]), datos)
        self.assertFalse(Usuario.objects.get(pk=vendedor.pk).has_perm("inventario.imprimir_qr"))
