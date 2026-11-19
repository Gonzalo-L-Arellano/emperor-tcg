"""Vistas generales del sitio que no pertenecen a una app."""

from django.db.models import Count, Min, OuterRef, Subquery, Sum
from django.shortcuts import render
from django.utils import timezone

from inventario.models import Carta, StockCarta
from torneos.models import Torneo

CARTAS_EN_INICIO = 8
TORNEOS_EN_INICIO = 3


def inicio(request):
    """Portada: cartas recién llegadas con stock y próximos torneos."""
    # Estado más barato con stock de cada carta: la tarjeta enlaza a su página de precio (la del QR).
    # Cuando exista el catálogo de `tienda`, la tarjeta debe enlazar a la ficha del catálogo.
    mas_barato = StockCarta.objects.filter(carta=OuterRef("pk"), stock__gt=0).order_by("precio", "pk")

    # El filtro va antes de annotate para que precio, stock y estados cuenten solo lo que tiene stock.
    cartas = (
        Carta.objects.filter(activo=True, stocks__stock__gt=0)
        .annotate(
            precio_desde=Min("stocks__precio"),
            stock_total=Sum("stocks__stock"),
            estados_disponibles=Count("stocks"),
            stock_mas_barato=Subquery(mas_barato.values("pk")[:1]),
        )
        .order_by("-fecha_creacion", "-pk")[:CARTAS_EN_INICIO]
    )

    torneos = (
        Torneo.objects.filter(fecha_hora__gte=timezone.now())
        .exclude(estado=Torneo.Estado.SUSPENDIDO)
        .select_related("producto_inscripcion", "premio_producto")
        .order_by("fecha_hora")[:TORNEOS_EN_INICIO]
    )
    return render(request, "inicio.html", {"cartas": cartas, "torneos": torneos})
