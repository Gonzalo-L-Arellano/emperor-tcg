"""Consultas de solo lectura del catálogo público (también las usa el inicio)."""

from django.db.models import Count, Min, Sum

from inventario.models import Carta, StockCarta, productos_de_tienda


def cartas_disponibles():
    """Cartas activas con al menos un estado con stock.

    El filtro va antes de annotate para que precio, stock y estados cuenten solo lo que tiene stock:
    - precio_desde: precio del estado más barato con stock
    - stock_total: unidades disponibles sumando todos sus estados
    - estados_disponibles: cuántos estados/idiomas tienen stock
    """
    return Carta.objects.filter(activo=True, stocks__stock__gt=0).annotate(
        precio_desde=Min("stocks__precio"),
        stock_total=Sum("stocks__stock"),
        estados_disponibles=Count("stocks"),
    )


def estados_con_stock(carta):
    """Estados e idiomas de una carta que se pueden comprar, del más barato al más caro."""
    return StockCarta.objects.filter(carta=carta, stock__gt=0).order_by("precio", "estado", "idioma")


def productos_disponibles():
    """Producto sellado activo con stock (sin los productos internos de inscripción a torneos)."""
    return productos_de_tienda().filter(activo=True, stock__gt=0)
