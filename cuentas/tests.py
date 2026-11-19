from django.test import TestCase
from django.urls import reverse

from .models import Usuario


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
            "last_name": "Pérez",
            "email": "ana@correo.cl",
            "telefono": "912345678",
            "password1": "Gundam-clave-2026",
            "password2": "Gundam-clave-2026",
        }
        datos.update(cambios)
        return datos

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
            {"first_name": "Nuevo", "last_name": "Nombre", "email": "nuevo@correo.cl", "telefono": "1"},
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
            {"first_name": "A", "last_name": "B", "email": "cliente1@correo.cl", "rol": Usuario.Rol.ADMINISTRADOR},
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
            {"first_name": "Luis", "last_name": "Soto", "email": "vendedor1@correo.cl", "telefono": ""},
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
