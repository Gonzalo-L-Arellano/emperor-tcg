"""
Consultas de los reportes del dueño. Solo leen: no hay modelos propios.

Todos los montos en pesos con IVA incluido (como se cobran). Solo cuentan ventas PAGADAS.
"""

from django.db.models import Count, F, Q, Sum
from django.db.models.functions import TruncDate

from compras.models import Compra, DetalleCompra
from inventario.models import CATEGORIA_INSCRIPCIONES, MovimientoStock, productos_de_tienda
from ventas.models import DetalleVenta, Venta


def ventas_del_periodo(desde, hasta):
    return Venta.objects.filter(estado=Venta.Estado.PAGADA, fecha__date__gte=desde, fecha__date__lte=hasta)


def resumen_ventas(desde, hasta):
    ventas = ventas_del_periodo(desde, hasta)
    totales = ventas.aggregate(cantidad=Count("id"), total=Sum("total"), descuentos=Sum("descuento"))
    total = totales["total"] or 0
    por_medio = list(ventas.values("medio_pago").annotate(cantidad=Count("id"), total=Sum("total")).order_by("-total"))
    for fila in por_medio:
        fila["nombre"] = Venta.MedioPago(fila["medio_pago"]).label
    return {
        "cantidad": totales["cantidad"],
        "total": total,
        "descuentos": totales["descuentos"] or 0,
        "ticket_promedio": round(total / totales["cantidad"]) if totales["cantidad"] else 0,
        "por_canal": list(ventas.values("canal").annotate(cantidad=Count("id"), total=Sum("total")).order_by("canal")),
        "por_medio": por_medio,
    }


def ventas_por_dia(desde, hasta):
    return list(
        ventas_del_periodo(desde, hasta)
        .annotate(dia=TruncDate("fecha"))
        .values("dia")
        .annotate(cantidad=Count("id"), total=Sum("total"))
        .order_by("dia")
    )


def mas_vendidos(desde, hasta, limite=10):
    """Productos y cartas con más unidades vendidas (sin las inscripciones a torneos)."""
    return list(
        DetalleVenta.objects.filter(venta__in=ventas_del_periodo(desde, hasta))
        .exclude(producto__categoria__nombre=CATEGORIA_INSCRIPCIONES)
        .values("descripcion")
        .annotate(unidades=Sum("cantidad"), total=Sum("subtotal"))
        .order_by("-unidades", "-total")[:limite]
    )


def resumen_compras(desde, hasta):
    """Compras de cartas a clientes (lo que pagó la tienda)."""
    compras = Compra.objects.filter(fecha__date__gte=desde, fecha__date__lte=hasta)
    totales = compras.aggregate(cantidad=Count("id"), total=Sum("total"))
    return {
        "cantidad": totales["cantidad"],
        "total": totales["total"] or 0,
        "unidades": DetalleCompra.objects.filter(compra__in=compras).aggregate(u=Sum("cantidad"))["u"] or 0,
        "por_medio": list(compras.values("medio_pago").annotate(total=Sum("total")).order_by("-total")),
    }


def ganancia_cartas(desde, hasta):
    """Ganancia de las cartas vendidas que la tienda compró a clientes.

    El costo de cada estado de carta es el promedio de lo que se pagó por él (todas las compras).
    Las cartas sin costo conocido (por ejemplo, salidas de abrir sobres) se informan aparte.
    El ingreso es el precio de la línea, antes del descuento general de la venta.
    """
    costos = {
        fila["stock_carta"]: fila["pagado"] / fila["unidades"]
        for fila in DetalleCompra.objects.values("stock_carta").annotate(
            unidades=Sum("cantidad"), pagado=Sum(F("cantidad") * F("precio_unitario"))
        )
    }
    vendidas = (
        DetalleVenta.objects.filter(venta__in=ventas_del_periodo(desde, hasta), stock_carta__isnull=False)
        .values("stock_carta")
        .annotate(unidades=Sum("cantidad"), ingreso=Sum("subtotal"))
    )
    resultado = {"ingreso": 0, "costo": 0, "unidades": 0, "ingreso_sin_costo": 0, "unidades_sin_costo": 0}
    for fila in vendidas:
        costo_promedio = costos.get(fila["stock_carta"])
        if costo_promedio is None:
            resultado["ingreso_sin_costo"] += fila["ingreso"]
            resultado["unidades_sin_costo"] += fila["unidades"]
        else:
            resultado["ingreso"] += fila["ingreso"]
            resultado["costo"] += round(costo_promedio * fila["unidades"])
            resultado["unidades"] += fila["unidades"]
    resultado["ganancia"] = resultado["ingreso"] - resultado["costo"]
    resultado["margen"] = round(100 * resultado["ganancia"] / resultado["ingreso"]) if resultado["ingreso"] else 0
    return resultado


def reparto_sellado():
    """Regla 70/30: de lo que salió de cada producto sellado, cuánto se vendió cerrado y cuánto se abrió.

    Se mira desde el inicio (por lanzamiento), no por periodo. Vendidas = ventas menos anulaciones.
    """
    Tipo = MovimientoStock.Tipo
    filas = (
        productos_de_tienda()
        .annotate(
            vendidas=-Sum("movimientos__cantidad", filter=Q(movimientos__tipo__in=[Tipo.VENTA, Tipo.ANULACION]), default=0),
            abiertas=-Sum("movimientos__cantidad", filter=Q(movimientos__tipo=Tipo.APERTURA), default=0),
        )
        .filter(Q(vendidas__gt=0) | Q(abiertas__gt=0))
        .select_related("expansion")
        .order_by("expansion__codigo", "nombre")
    )
    resultado = []
    for producto in filas:
        salidas = producto.vendidas + producto.abiertas
        producto.porcentaje_abierto = round(100 * producto.abiertas / salidas)
        producto.porcentaje_vendido = 100 - producto.porcentaje_abierto
        resultado.append(producto)
    return resultado
