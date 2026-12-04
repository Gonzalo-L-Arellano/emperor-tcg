"""Datos del panel de gestión: resumen del día, clientes y búsqueda general. Solo leen."""

import re
from datetime import timedelta

from django.db.models import Count, F, Max, Q, Sum
from django.utils import timezone

from compras.models import Cita, Compra
from cuentas.models import Usuario
from inventario.models import Carta, productos_de_tienda
from torneos.models import Torneo
from ventas.caja import resumen_del_dia
from ventas.models import Venta, ventas_con_retiro


def retiros_por_preparar():
    """Pedidos web pagados que todavía no se marcan como listos."""
    return ventas_con_retiro().filter(estado=Venta.Estado.PAGADA, entregada=False, fecha_lista_retiro__isnull=True)


def reembolsos_pendientes():
    return Venta.objects.filter(requiere_reembolso=True, reembolsada=False)


def resumen_de_hoy():
    hoy = timezone.localdate()
    ventas_hoy = Venta.objects.filter(estado=Venta.Estado.PAGADA, fecha__date=hoy)
    totales = ventas_hoy.aggregate(cantidad=Count("id"), total=Sum("total"))
    caja = resumen_del_dia(hoy)
    return {
        "ventas_cantidad": totales["cantidad"],
        "ventas_total": totales["total"] or 0,
        "ventas_web": ventas_hoy.filter(canal=Venta.Canal.WEB).count(),
        "efectivo_neto": caja["efectivo_ventas_menos_compras"],
        "por_preparar": retiros_por_preparar().count(),
        "listos": ventas_con_retiro().filter(
            estado=Venta.Estado.PAGADA, entregada=False, fecha_lista_retiro__isnull=False
        ).count(),
        "productos_criticos": productos_de_tienda().filter(activo=True, stock__lte=F("stock_critico")).count(),
        "cartas_ultima_unidad": Carta.objects.filter(activo=True)
        .annotate(total=Sum("stocks__stock")).filter(total=1).count(),
    }


def agenda_de_hoy():
    hoy = timezone.localdate()
    return {
        "citas": Cita.objects.filter(fecha_hora__date=hoy, estado=Cita.Estado.AGENDADA)
        .select_related("cliente").prefetch_related("items__carta_buscada__carta").order_by("fecha_hora"),
        "torneos": Torneo.objects.select_related("producto_inscripcion").filter(
            fecha_hora__date__gte=hoy, fecha_hora__date__lte=hoy + timedelta(days=7)
        ).exclude(estado=Torneo.Estado.SUSPENDIDO).order_by("fecha_hora"),
    }


def clientes(texto=""):
    """Clientes con su resumen de compras (solo ventas pagadas)."""
    pagadas = Q(compras__estado=Venta.Estado.PAGADA)
    lista = Usuario.objects.filter(rol=Usuario.Rol.CLIENTE).annotate(
        cantidad_compras=Count("compras", filter=pagadas),
        total_comprado=Sum("compras__total", filter=pagadas, default=0),
        ultima_compra=Max("compras__fecha", filter=pagadas),
    )
    if texto:
        lista = lista.filter(
            Q(username__icontains=texto) | Q(first_name__icontains=texto) | Q(last_name__icontains=texto)
            | Q(apellido_materno__icontains=texto)
            | Q(email__icontains=texto) | Q(telefono__icontains=texto)
        )
    return lista.order_by("-ultima_compra", "username")


FOLIO = re.compile(r"^(V|C|T)-?0*(\d+)$", re.IGNORECASE)


def buscar(texto, limite=10):
    """Busca en ventas, compras, cartas, productos, clientes y torneos.

    Si el texto es un folio exacto (V-000123, C-000004, T-0002) devuelve `directo` con la dirección
    para ir de inmediato.
    """
    texto = texto.strip()
    resultado = {"directo": None}
    folio = FOLIO.match(texto)
    if folio:
        letra, numero = folio.group(1).upper(), int(folio.group(2))
        modelo, url = {"V": (Venta, "ventas:detalle_venta"), "C": (Compra, "compras:detalle_compra"),
                       "T": (Torneo, "torneos:gestionar_torneo")}[letra]
        if modelo.objects.filter(pk=numero).exists():
            resultado["directo"] = (url, numero)
            return resultado

    resultado["cartas"] = list(
        Carta.objects.filter(Q(codigo__icontains=texto) | Q(nombre__icontains=texto))
        .select_related("expansion").annotate(stock_total=Sum("stocks__stock")).order_by("codigo")[:limite]
    )
    resultado["productos"] = list(
        productos_de_tienda()
        .filter(Q(nombre__icontains=texto) | Q(sku__icontains=texto) | Q(codigo_barras=texto))
        .order_by("nombre")[:limite]
    )
    resultado["clientes"] = list(clientes(texto)[:limite])
    resultado["torneos"] = list(Torneo.objects.filter(nombre__icontains=texto).order_by("-fecha_hora")[:limite])
    resultado["total"] = sum(len(resultado[clave]) for clave in ("cartas", "productos", "clientes", "torneos"))
    return resultado
