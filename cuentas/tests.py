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
