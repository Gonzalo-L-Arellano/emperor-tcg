"""
Leer filtros de la URL sin que un valor raro rompa la página (error 500).

Los filtros llegan escritos por el usuario (o editados a mano en la dirección): si no sirven,
se ignoran y la lista se muestra sin ese filtro.
"""

from django.utils.dateparse import parse_date


def id_valido(valor):
    """Número de id (expansión, categoría...) o None si no es un número."""
    return int(valor) if valor and valor.isdigit() else None


def fecha_valida(valor):
    """Fecha AAAA-MM-DD o None si falta o no existe (por ejemplo 2026-13-45)."""
    try:
        return parse_date(valor or "")
    except ValueError:
        return None


def filtrar_ids(queryset, request, *campos):
    """Aplica ?<campo>=<id> para cada campo de llave foránea que venga con un número válido."""
    for campo in campos:
        valor = id_valido(request.GET.get(campo))
        if valor is not None:
            queryset = queryset.filter(**{f"{campo}_id": valor})
    return queryset


def estado_pedido(request, actual):
    """Para los botones activar/desactivar: el formulario envía `activar=1` o `activar=0`.

    Así, si el botón se presiona dos veces (o se reenvía el formulario), el resultado es el mismo
    y no vuelve al estado anterior. Sin ese dato se invierte el estado actual.
    """
    valor = request.POST.get("activar")
    if valor in ("0", "1"):
        return valor == "1"
    return not actual
