"""Datos de contacto de la tienda que se muestran en el sitio. Si cambian, se editan solo aquí."""

from django.conf import settings

DIRECCION = "Av. Apoquindo 5681, Las Condes, Santiago"
HORARIO = "14:00 a 22:00"
WHATSAPP = "+56 9 8265 3616"
WHATSAPP_URL = "https://wa.me/56982653616"
INSTAGRAM = "@emperortcgcl"
INSTAGRAM_URL = "https://www.instagram.com/emperortcgcl/"
CORREO = "emperortcgcontacto@gmail.com"


def contexto(request):
    """Procesador de contexto: deja estos datos disponibles en todas las plantillas.

    `url_sitio` (sin / final) arma direcciones completas para la vista previa al compartir
    (WhatsApp, Instagram): usa SITIO_URL del .env o, si no está, la dirección actual.
    """
    return {
        "url_sitio": settings.SITIO_URL or request.build_absolute_uri("/").rstrip("/"),
        "tienda_direccion": DIRECCION, "tienda_horario": HORARIO,
        "whatsapp": WHATSAPP, "whatsapp_url": WHATSAPP_URL,
        "instagram": INSTAGRAM, "instagram_url": INSTAGRAM_URL, "tienda_correo": CORREO,
    }
