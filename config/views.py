"""Vistas generales del sitio que no pertenecen a una app."""

from django.shortcuts import render
from django.utils import timezone

from tienda.consultas import cartas_disponibles
from torneos.models import Torneo

CARTAS_EN_INICIO = 8
TORNEOS_EN_INICIO = 3


def inicio(request):
    """Portada: cartas recién llegadas con stock y próximos torneos."""
    # Mismas cartas que el catálogo de la tienda (cada tarjeta enlaza a su ficha)
    cartas = cartas_disponibles().order_by("-fecha_creacion", "-pk")[:CARTAS_EN_INICIO]

    torneos = (
        Torneo.objects.filter(fecha_hora__gte=timezone.now())
        .exclude(estado=Torneo.Estado.SUSPENDIDO)
        .select_related("producto_inscripcion", "premio_producto")
        .order_by("fecha_hora")[:TORNEOS_EN_INICIO]
    )
    return render(request, "inicio.html", {"cartas": cartas, "torneos": torneos})
