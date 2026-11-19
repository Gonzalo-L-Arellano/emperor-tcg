"""Resúmenes de actividad para el perfil (cuentas/views.py). Solo lectura.

Las cifras de toda la tienda van en reportes; aquí solo lo propio de cada usuario.
"""

from django.db.models import Count, Sum
from django.utils import timezone

from inventario.models import MovimientoStock

from .models import Venta, ventas_con_retiro


def _cantidad_y_monto(ventas):
    datos = ventas.aggregate(cantidad=Count("pk"), monto=Sum("total"))
    return datos["cantidad"], datos["monto"] or 0


def actividad_del_personal(usuario):
    """Ventas que registró el vendedor/administrador (hoy y en el mes) y sus últimos movimientos de stock."""
    hoy = timezone.localdate()
    pagadas = Venta.objects.filter(vendedor=usuario, estado=Venta.Estado.PAGADA)
    ventas_hoy, monto_hoy = _cantidad_y_monto(pagadas.filter(fecha__date=hoy))
    ventas_mes, monto_mes = _cantidad_y_monto(pagadas.filter(fecha__year=hoy.year, fecha__month=hoy.month))
    return {
        "ventas_hoy": ventas_hoy,
        "monto_hoy": monto_hoy,
        "ventas_mes": ventas_mes,
        "monto_mes": monto_mes,
        "ultimas_ventas": Venta.objects.filter(vendedor=usuario)[:5],
        "ultimos_movimientos": MovimientoStock.objects.filter(usuario=usuario)
        .select_related("producto", "stock_carta__carta")[:10],
    }


def resumen_del_cliente(usuario):
    """Compras pagadas del cliente y cuántas tiene listas para retirar en la tienda."""
    compras, monto = _cantidad_y_monto(Venta.objects.filter(cliente=usuario, estado=Venta.Estado.PAGADA))
    listas = ventas_con_retiro().filter(
        cliente=usuario, estado=Venta.Estado.PAGADA, entregada=False, fecha_lista_retiro__isnull=False
    )
    return {
        "compras": compras,
        "monto_compras": monto,
        "listas_para_retiro": listas.count(),
        "ultimas_compras": Venta.objects.filter(cliente=usuario)[:5],
    }
