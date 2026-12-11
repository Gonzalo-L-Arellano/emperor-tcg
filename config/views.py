"""Vistas generales del sitio que no pertenecen a una app."""

from django.shortcuts import render
from django.utils import timezone

from compras.servicios import cartas_buscadas_vigentes
from tienda.consultas import cartas_disponibles
from torneos.models import Torneo, torneos_inscritos

CARTAS_EN_INICIO = 8
TORNEOS_EN_INICIO = 3
BUSCADAS_EN_INICIO = 3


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
    # «Se busca»: las destacadas primero (ya vienen ordenadas), máximo 3
    buscadas = cartas_buscadas_vigentes()
    contexto = {
        "cartas": cartas,
        "torneos": torneos,
        "ids_inscritos": torneos_inscritos(request.user),  # la tarjeta del torneo muestra «Ya inscrito»
        "buscadas": buscadas[:BUSCADAS_EN_INICIO],
        "total_buscadas": len(buscadas),
    }
    return render(request, "inicio.html", contexto)
