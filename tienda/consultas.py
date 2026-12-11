"""Consultas de solo lectura del catálogo público (también las usa el inicio)."""

from django.db.models import Count, Min, OuterRef, Q, Subquery, Sum
from django.db.models.functions import Coalesce

from config.busqueda import buscar
from inventario.models import StockCarta, cartas_vendibles, productos_vendibles


def cartas_disponibles(cartas=None):
    """Cartas activas con al menos un estado con stock.

    El filtro va antes de annotate para que precio, stock y estados cuenten solo lo que tiene stock:
    - precio_desde: precio del estado más barato con stock
    - stock_total: unidades disponibles sumando todos sus estados
    - estados_disponibles: cuántos estados tienen stock
    """
    cartas = cartas_vendibles() if cartas is None else cartas
    return _con_estado_desde(cartas.filter(stocks__stock__gt=0).annotate(
        precio_desde=Min("stocks__precio"),
        stock_total=Sum("stocks__stock"),
        estados_disponibles=Count("stocks"),
    ))


def _con_estado_desde(cartas):
    """Agrega el estado más barato con stock (el del precio «desde» de la tarjeta): es el que se agrega al
    carrito con los botones rápidos del catálogo (stock_desde_id y estado_desde)."""
    mas_barato = StockCarta.objects.filter(carta=OuterRef("pk"), stock__gt=0).order_by("precio", "estado")
    return cartas.annotate(
        stock_desde_id=Subquery(mas_barato.values("pk")[:1]),
        estado_desde=Subquery(mas_barato.values("estado")[:1]),
    )


def cartas_del_catalogo(incluir_agotadas=False, buscar_texto=""):
    """Igual que cartas_disponibles(), pero con la opción de mostrar también las agotadas
    (para que el cliente pueda agregarlas a su lista de deseos). En las agotadas stock_total es 0.

    `buscar_texto` filtra por código y nombre antes de sumar el stock (sin tildes ni mayúsculas)."""
    base = buscar(cartas_vendibles(), buscar_texto, "codigo", "nombre")
    if not incluir_agotadas:
        return cartas_disponibles(base)
    con_stock = Q(stocks__stock__gt=0)
    return _con_estado_desde(base.annotate(
        precio_desde=Min("stocks__precio", filter=con_stock),
        stock_total=Coalesce(Sum("stocks__stock"), 0),
        estados_disponibles=Count("stocks", filter=con_stock),
    ))


def estados_con_stock(carta):
    """Estados de una carta que se pueden comprar, del más barato al más caro.
    Una carta con la venta pausada o de una expansión bloqueada no tiene ninguno."""
    if not carta.vendible:
        return StockCarta.objects.none()
    return StockCarta.objects.filter(carta=carta, stock__gt=0).order_by("precio", "estado")


def productos_disponibles():
    """Producto sellado activo con stock (sin los productos internos de inscripción a torneos)."""
    return productos_vendibles().filter(stock__gt=0)
