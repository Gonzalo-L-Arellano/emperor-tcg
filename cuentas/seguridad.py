"""
Seguridad de las cuentas: límite de intentos de inicio de sesión y verificación del correo.

Límite de intentos: tras MAX_INTENTOS fallidos con un mismo usuario (o MAX_INTENTOS_IP desde una
misma dirección IP) se bloquea el ingreso por MINUTOS_BLOQUEO. Se cuenta en la caché de Django
(en memoria; con varios procesos en producción conviene la caché en base de datos). Detrás de un
proxy (DETRAS_DE_PROXY) todas las visitas traen la IP del proxy, así que solo se cuenta por usuario:
si no, 20 errores de clientes distintos bloquearían el ingreso a todos.

Verificación del correo: igual que «recuperar contraseña». El enlace lleva el id del usuario y un
token firmado con la SECRET_KEY que incluye el correo y `email_verificado`, así deja de servir
cuando se usa o si cambia el correo, y vence en PASSWORD_RESET_TIMEOUT (24 horas).
"""

from django.conf import settings
from django.contrib.auth.tokens import PasswordResetTokenGenerator
from django.core.cache import cache
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from config.correos import enviar_correo, url_absoluta

MAX_INTENTOS = 5
MAX_INTENTOS_IP = 20
MINUTOS_BLOQUEO = 15


# --- Límite de intentos ---


def _claves(request, username):
    claves = [(f"login-fallido:usuario:{(username or '').strip().lower()}", MAX_INTENTOS)]
    if request is not None and not settings.DETRAS_DE_PROXY:
        claves.append((f"login-fallido:ip:{request.META.get('REMOTE_ADDR', '')}", MAX_INTENTOS_IP))
    return claves


def ingreso_bloqueado(request, username):
    return any(cache.get(clave, 0) >= maximo for clave, maximo in _claves(request, username))


def registrar_fallo(request, username):
    for clave, _ in _claves(request, username):
        cache.add(clave, 0, MINUTOS_BLOQUEO * 60)
        try:
            cache.incr(clave)
        except ValueError:  # la clave venció justo entre add e incr
            cache.set(clave, 1, MINUTOS_BLOQUEO * 60)


def limpiar_fallos(request, username):
    cache.delete(_claves(request, username)[0][0])


# --- Verificación del correo ---


class TokenVerificacion(PasswordResetTokenGenerator):
    key_salt = "cuentas.seguridad.TokenVerificacion"

    def _make_hash_value(self, usuario, momento):
        return f"{usuario.pk}{momento}{usuario.email}{usuario.email_verificado}"


token_verificacion = TokenVerificacion()


def enviar_verificacion(usuario):
    """Envía el enlace de confirmación. Devuelve False si no se pudo enviar (queda en el log)."""
    if not usuario.email:
        return False
    uid = urlsafe_base64_encode(force_bytes(usuario.pk))
    enlace = url_absoluta(reverse("cuentas:verificar_correo", args=[uid, token_verificacion.make_token(usuario)]))
    return enviar_correo(usuario.email, "Confirma tu correo", "verificar_correo", {"usuario": usuario, "enlace": enlace})
