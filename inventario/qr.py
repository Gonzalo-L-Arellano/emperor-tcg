"""Códigos QR de precios: cada QR apunta a la página pública de una carta en un estado."""

import segno
from django.conf import settings
from django.urls import reverse
from django.utils.safestring import mark_safe


def url_publica(request, stock_carta):
    """Dirección completa que lleva el QR. Usa SITIO_URL si está configurada."""
    ruta = reverse("inventario:precio_publico", args=[stock_carta.pk])
    if settings.SITIO_URL:
        return settings.SITIO_URL + ruta
    return request.build_absolute_uri(ruta)


def svg(url):
    """SVG del QR, escalable con CSS. Lo genera la librería a partir de nuestra URL, por eso es seguro."""
    return mark_safe(segno.make(url, error="m").svg_inline(border=2, omitsize=True))
