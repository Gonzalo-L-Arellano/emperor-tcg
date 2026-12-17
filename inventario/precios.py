"""
Historial de precio de venta y de costo promedio de cada estado de una carta, para los gráficos.

- Precio: sale de HistorialPrecio (cada cambio guarda el precio anterior y el nuevo).
- Costo promedio: se reconstruye repitiendo los movimientos del kardex con la misma fórmula de
  stock.costo_promedio_nuevo(), así sirve también para los datos que ya existían.

Las series son listas de puntos [fecha, valor] ordenadas por fecha; el gráfico (static/js/grafico_precios.js)
las dibuja como escalones (el valor se mantiene hasta el siguiente cambio).
"""

from django.utils import timezone

from .models import HistorialPrecio, MovimientoStock
from .stock import costo_promedio_nuevo


def _inicio(stock_carta):
    """Desde cuándo existe el estado: su primer movimiento o cambio de precio (o la creación de la carta)."""
    fechas = [stock_carta.carta.fecha_creacion]
    primer_movimiento = stock_carta.movimientos.order_by("fecha", "id").values_list("fecha", flat=True).first()
    primer_cambio = stock_carta.historial_precios.order_by("fecha", "id").values_list("fecha", flat=True).first()
    fechas += [fecha for fecha in (primer_movimiento, primer_cambio) if fecha]
    return min(fechas)


def serie_precio(stock_carta, cambios=None):
    """[[fecha, precio], ...] desde que existe el estado hasta ahora."""
    if cambios is None:
        cambios = list(stock_carta.historial_precios.order_by("fecha", "id"))
    precio_inicial = cambios[0].precio_anterior if cambios else stock_carta.precio
    serie = [[_inicio(stock_carta), precio_inicial]]
    serie += [[cambio.fecha, cambio.precio_nuevo] for cambio in cambios]
    serie.append([timezone.now(), stock_carta.precio])
    return serie


def serie_costo(item):
    """[[fecha, costo promedio], ...] de un Producto o StockCarta. Vacía si nunca tuvo costo."""
    promedio = 0
    serie = []
    movimientos = item.movimientos.filter(cantidad__gt=0, costo_unitario__isnull=False).order_by("fecha", "id")
    for movimiento in movimientos.only("fecha", "cantidad", "stock_anterior", "costo_unitario"):
        nuevo = costo_promedio_nuevo(movimiento.stock_anterior, promedio, movimiento.cantidad, movimiento.costo_unitario)
        if nuevo != promedio:
            promedio = nuevo
            serie.append([movimiento.fecha, promedio])
    if serie:
        # El valor guardado manda (por si algún dato antiguo no calza con la reconstrucción)
        serie.append([timezone.now(), item.costo_promedio or promedio])
    return serie


def _iso(serie):
    return [[timezone.localtime(fecha).isoformat(timespec="minutes"), valor] for fecha, valor in serie]


def datos_grafico(carta, con_costo=False):
    """Datos para el gráfico de la ficha (se pasan a la plantilla con json_script).

    Un elemento por estado de la carta, del mejor (NM) al peor. `con_costo` agrega el costo promedio
    (solo para el dueño: el público ve solo el precio de venta).
    """
    estados = []
    orden = {valor: posicion for posicion, valor in enumerate(["NM", "LP", "MP", "HP", "DMG"])}
    stocks = sorted(carta.stocks.all(), key=lambda stock: orden.get(stock.estado, 99))
    for stock_carta in stocks:
        estado = {
            "estado": stock_carta.estado,
            "nombre": stock_carta.get_estado_display(),
            "precio": _iso(serie_precio(stock_carta)),
        }
        if con_costo:
            estado["costo"] = _iso(serie_costo(stock_carta))
        estados.append(estado)
    return {"estados": estados}


def resumen_por_estado(carta):
    """Por cada estado de la carta: precio actual, precio con que partió, cuántas veces cambió, variación
    total (del primero al actual) y fecha del último cambio. Para las tarjetas del historial individual."""
    resumen = []
    for stock_carta in carta.stocks.all():
        cambios = list(stock_carta.historial_precios.order_by("fecha", "id"))
        inicial = cambios[0].precio_anterior if cambios else stock_carta.precio
        resumen.append({
            "stock": stock_carta,
            "inicial": inicial,
            "cambios": len(cambios),
            "variacion": variacion(inicial, stock_carta.precio) if cambios else None,
            "ultimo_cambio": cambios[-1].fecha if cambios else None,
        })
    return resumen


def ultimos_cambios(carta, limite=10):
    """Últimos cambios de precio de todos los estados de la carta, con su variación en %."""
    cambios = list(
        HistorialPrecio.objects.filter(stock_carta__carta=carta).select_related("stock_carta", "usuario")[:limite]
    )
    for cambio in cambios:
        cambio.variacion = variacion(cambio.precio_anterior, cambio.precio_nuevo)
    return cambios


def margen_bruto(precio, costo):
    """Margen bruto en % sobre el precio sin IVA (igual que en los reportes): (neto − costo) ÷ neto.
    Ej: precio $11.900 (neto $10.000) y costo $7.000 → 30."""
    from ventas.servicios import calcular_iva

    neto = calcular_iva(precio)[0]
    return round(100 * (neto - costo) / neto) if neto else None


def variacion(anterior, nuevo):
    """Cambio porcentual redondeado (ej. 10000 → 12000 = 20). None si no hay precio anterior."""
    if not anterior:
        return None
    return round(100 * (nuevo - anterior) / anterior)


def movimientos_con_costo(item, limite=10):
    """Últimas entradas que fijaron costo (recepciones, compras a clientes, entradas con costo)."""
    tipos = [MovimientoStock.Tipo.RECEPCION, MovimientoStock.Tipo.COMPRA_CLIENTE, MovimientoStock.Tipo.ENTRADA]
    return item.movimientos.filter(tipo__in=tipos, costo_unitario__isnull=False).select_related("usuario")[:limite]
