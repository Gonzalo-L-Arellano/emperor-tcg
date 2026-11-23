"""
Envío de correos del sistema (una sola función para todos los módulos).

Cómo se envían lo decide el .env (ver settings): sin datos de Gmail se muestran en la
consola del servidor; con EMAIL_HOST_USER y EMAIL_HOST_PASSWORD salen por Gmail.

Un correo que falla NUNCA debe deshacer la acción que lo originó (una venta, una cita):
el error queda en el log y la función devuelve False.
"""

import logging

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.template.loader import render_to_string

logger = logging.getLogger(__name__)


def url_absoluta(ruta):
    """Dirección completa para un enlace dentro de un correo (ruta = resultado de reverse)."""
    return (settings.SITIO_URL or "http://127.0.0.1:8000") + ruta


def enviar_correo(destinatario, asunto, plantilla, contexto=None):
    """Envía un correo de texto armado con templates/correos/<plantilla>.txt. Devuelve True si salió."""
    if not destinatario:
        return False
    contexto = {**(contexto or {}), "sitio_url": url_absoluta("/")}
    try:
        cuerpo = render_to_string(f"correos/{plantilla}.txt", contexto)
        send_mail(f"Emperor TCG · {asunto}", cuerpo, None, [destinatario])
    except Exception:  # SMTP caído, puerto bloqueado, clave mala...: la acción sigue igual
        logger.exception("No se pudo enviar el correo '%s' a %s", asunto, destinatario)
        return False
    return True


def enviar_correo_al_confirmar(destinatario, asunto, plantilla, contexto=None):
    """Igual que enviar_correo, pero espera a que la transacción actual se guarde.

    Usar dentro de funciones @transaction.atomic: si la operación se deshace, no se avisa nada.
    """
    transaction.on_commit(lambda: enviar_correo(destinatario, asunto, plantilla, contexto))
