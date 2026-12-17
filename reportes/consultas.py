"""
Consultas de los reportes del dueño. Solo leen: no hay modelos propios.

Nombres estándar (los mismos en el panel y en el Excel):
- Ingresos: lo cobrado en ventas PAGADAS. Se muestran con IVA (lo que pagó el cliente), el IVA aparte
  y el neto (sin IVA), que es lo que realmente queda para la tienda.
- Costo de ventas: el costo promedio guardado en cada línea al vender (los costos se registran netos:
  las compras a clientes no llevan IVA y las facturas de proveedores se ingresan sin IVA).
- Margen bruto: ingresos netos − costo de ventas (y su % sobre los ingresos netos).
- Egresos: lo pagado por mercadería (compras a clientes y recepciones de proveedores).
- Mermas y salidas, y Valor del inventario.
"""

from django.db.models import Count, F, Q, Sum
from django.db.models.functions import Coalesce, TruncDate

from compras.models import Compra, DetalleCompra
from inventario.models import CATEGORIA_INSCRIPCIONES, MovimientoStock, Recepcion, StockCarta, productos_de_tienda
from ventas.models import DetalleVenta, Venta
from ventas.servicios import calcular_iva


def ventas_del_periodo(desde, hasta):
    return Venta.objects.filter(estado=Venta.Estado.PAGADA, fecha__date__gte=desde, fecha__date__lte=hasta)


def resumen_ventas(desde, hasta):
    ventas = ventas_del_periodo(desde, hasta)
    totales = ventas.aggregate(cantidad=Count("id"), total=Sum("total"), descuentos=Sum("descuento"),
                               neto=Sum("neto"), iva=Sum("iva"))
    total = totales["total"] or 0
    por_medio = list(ventas.values("medio_pago").annotate(cantidad=Count("id"), total=Sum("total")).order_by("-total"))
    for fila in por_medio:
        fila["nombre"] = Venta.MedioPago(fila["medio_pago"]).label
    return {
        "cantidad": totales["cantidad"],
        "total": total,
        "neto": totales["neto"] or 0,
        "iva": totales["iva"] or 0,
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


def egresos(desde, hasta):
    """Lo pagado por mercadería en el periodo: compras a clientes y recepciones de proveedores
    (por la fecha de la factura o guía)."""
    compras = resumen_compras(desde, hasta)
    recepciones = Recepcion.objects.filter(fecha_documento__gte=desde, fecha_documento__lte=hasta).aggregate(
        cantidad=Count("id"), total=Sum("total"),
    )
    proveedores = recepciones["total"] or 0
    return {
        "compras_clientes": compras["total"],
        "cantidad_compras": compras["cantidad"],
        "proveedores": proveedores,
        "cantidad_recepciones": recepciones["cantidad"],
        "total": compras["total"] + proveedores,
    }


def _margen_de(detalles):
    """Ingresos, costo de ventas y margen bruto de unas líneas de venta, con el costo guardado al vender.

    El margen se calcula sobre el ingreso neto (sin IVA), porque el IVA no es de la tienda.
    Las líneas sin costo registrado (por ejemplo, cartas salidas de abrir sobres) se informan
    aparte, para no inflar el margen.
    """
    con_costo = detalles.filter(costo_unitario__isnull=False).aggregate(
        unidades=Sum("cantidad"), ingreso=Sum("subtotal"), costo=Sum(F("cantidad") * F("costo_unitario")),
    )
    sin_costo = detalles.filter(costo_unitario__isnull=True).aggregate(unidades=Sum("cantidad"), ingreso=Sum("subtotal"))
    resultado = {
        "unidades": con_costo["unidades"] or 0,
        "ingreso": con_costo["ingreso"] or 0,
        "costo": con_costo["costo"] or 0,
        "unidades_sin_costo": sin_costo["unidades"] or 0,
        "ingreso_sin_costo": sin_costo["ingreso"] or 0,
    }
    resultado["neto"], resultado["iva"] = calcular_iva(resultado["ingreso"])
    resultado["margen"] = resultado["neto"] - resultado["costo"]
    resultado["porcentaje"] = round(100 * resultado["margen"] / resultado["neto"]) if resultado["neto"] else 0
    return resultado


def margen_bruto(desde, hasta):
    """Margen bruto del periodo: sellado, cartas sueltas y total.

    Cada línea de venta guarda el costo promedio del producto o carta al momento de vender
    (DetalleVenta.costo_unitario). El ingreso es el precio de la línea, antes del descuento general
    de la venta. Las inscripciones a torneos no tienen costo y no se cuentan.
    """
    detalles = DetalleVenta.objects.filter(venta__in=ventas_del_periodo(desde, hasta))
    sellado = detalles.filter(producto__isnull=False).exclude(producto__categoria__nombre=CATEGORIA_INSCRIPCIONES)
    cartas = detalles.filter(stock_carta__isnull=False)
    return {
        "sellado": _margen_de(sellado),
        "cartas": _margen_de(cartas),
        "total": _margen_de(detalles.exclude(producto__categoria__nombre=CATEGORIA_INSCRIPCIONES)),
    }


def valorizacion_inventario():
    """Lo que vale hoy el stock: a costo (lo invertido) y a precio de venta (lo que se podría vender)."""
    resultado = {}
    for nombre, items in (
        ("sellado", productos_de_tienda().filter(activo=True, stock__gt=0)),
        ("cartas", StockCarta.objects.filter(carta__activo=True, stock__gt=0)),
    ):
        totales = items.aggregate(
            unidades=Sum("stock"),
            a_costo=Sum(F("stock") * F("costo_promedio")),
            a_precio=Sum(F("stock") * F("precio")),
            unidades_sin_costo=Sum("stock", filter=Q(costo_promedio=0)),
            a_precio_sin_costo=Sum(F("stock") * F("precio"), filter=Q(costo_promedio=0)),
        )
        resultado[nombre] = {clave: valor or 0 for clave, valor in totales.items()}
    return resultado


def salidas_de_stock(desde, hasta):
    """Mermas, pérdidas, uso interno y devoluciones (salidas manuales) por causa, con su costo.

    También el sellado abierto en el periodo, que se transforma en cartas sueltas.
    """
    Tipo = MovimientoStock.Tipo
    movimientos = MovimientoStock.objects.filter(fecha__date__gte=desde, fecha__date__lte=hasta)
    costo = Sum(-F("cantidad") * Coalesce("costo_unitario", 0))
    por_causa = list(
        movimientos.filter(tipo=Tipo.SALIDA).values("causa")
        .annotate(unidades=-Sum("cantidad"), costo=costo, movimientos=Count("id"))
        .order_by("-costo", "causa")
    )
    for fila in por_causa:
        fila["nombre"] = MovimientoStock.Causa(fila["causa"]).label if fila["causa"] else "Sin causa"
    abierto = movimientos.filter(tipo=Tipo.APERTURA).aggregate(unidades=-Sum("cantidad"), costo=costo)
    return {
        "por_causa": por_causa,
        "unidades": sum(fila["unidades"] for fila in por_causa),
        "costo": sum(fila["costo"] for fila in por_causa),
        "abierto_unidades": abierto["unidades"] or 0,
        "abierto_costo": abierto["costo"] or 0,
    }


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
