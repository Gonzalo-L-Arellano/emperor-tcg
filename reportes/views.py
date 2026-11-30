from django.shortcuts import render

from config.excel import Hoja, respuesta_excel
from cuentas.permisos import solo_administrador
from ventas.models import Venta

from . import consultas
from .forms import PeriodoForm


def _periodo(request):
    """Periodo pedido en la URL; si falta o está mal, el mes actual."""
    desde, hasta = PeriodoForm.periodo_por_defecto()
    form = PeriodoForm(request.GET or {"desde": desde, "hasta": hasta})
    if form.is_valid():
        desde, hasta = form.cleaned_data["desde"], form.cleaned_data["hasta"]
    return form, desde, hasta


def _filas_valorizacion():
    valor = consultas.valorizacion_inventario()
    return [("Sellado", valor["sellado"]), ("Cartas sueltas", valor["cartas"])]


@solo_administrador
def panel(request):
    """Reportes del dueño para un periodo (por defecto, el mes actual)."""
    form, desde, hasta = _periodo(request)

    contexto = {
        "form": form,
        "desde": desde,
        "hasta": hasta,
        "ventas": consultas.resumen_ventas(desde, hasta),
        "por_dia": consultas.ventas_por_dia(desde, hasta),
        "mas_vendidos": consultas.mas_vendidos(desde, hasta),
        "compras": consultas.resumen_compras(desde, hasta),
        "ganancia": consultas.ganancia(desde, hasta),
        "salidas": consultas.salidas_de_stock(desde, hasta),
        "valorizacion_filas": _filas_valorizacion(),
        "sellado": consultas.reparto_sellado(),
    }
    return render(request, "reportes/panel.html", contexto)


@solo_administrador
def exportar(request):
    """Los mismos reportes del periodo, en un Excel con una hoja por reporte."""
    _, desde, hasta = _periodo(request)
    ventas = consultas.resumen_ventas(desde, hasta)
    compras = consultas.resumen_compras(desde, hasta)
    ganancia = consultas.ganancia(desde, hasta)
    salidas = consultas.salidas_de_stock(desde, hasta)
    resumen = [
        ["Periodo", f"{desde:%d/%m/%Y} al {hasta:%d/%m/%Y}"],
        ["Ventas pagadas (cantidad)", ventas["cantidad"]],
        ["Ventas pagadas (total)", ventas["total"]],
        ["Ticket promedio", ventas["ticket_promedio"]],
        ["Descuentos", ventas["descuentos"]],
        ["Compras a clientes (cantidad)", compras["cantidad"]],
        ["Compras a clientes (total pagado)", compras["total"]],
        ["Cartas compradas a clientes", compras["unidades"]],
    ]
    return respuesta_excel(f"reportes_{desde:%Y-%m-%d}_al_{hasta:%Y-%m-%d}", [
        Hoja("Resumen", ["Dato", "Valor"], resumen),
        Hoja("Por canal", ["Canal", "Ventas", "Total"],
             [[Venta.Canal(f["canal"]).label, f["cantidad"], f["total"]] for f in ventas["por_canal"]], pesos=["Total"]),
        Hoja("Por medio de pago", ["Medio de pago", "Ventas", "Total"],
             [[f["nombre"], f["cantidad"], f["total"]] for f in ventas["por_medio"]], pesos=["Total"]),
        Hoja("Por día", ["Día", "Ventas", "Total"],
             [[f["dia"], f["cantidad"], f["total"]] for f in consultas.ventas_por_dia(desde, hasta)], pesos=["Total"]),
        Hoja("Más vendidos", ["Producto o carta", "Unidades", "Total"],
             [[f["descripcion"], f["unidades"], f["total"]] for f in consultas.mas_vendidos(desde, hasta, limite=50)],
             pesos=["Total"]),
        Hoja("Ganancia", ["Dato", "Sellado", "Cartas sueltas", "Total"], [
            [titulo] + [ganancia[parte][clave] for parte in ("sellado", "cartas", "total")]
            for titulo, clave in (
                ("Unidades vendidas con costo", "unidades"), ("Ingreso", "ingreso"), ("Costo", "costo"),
                ("Ganancia", "ganancia"), ("Margen (%)", "margen"),
                ("Unidades vendidas sin costo registrado", "unidades_sin_costo"),
                ("Ingreso sin costo registrado", "ingreso_sin_costo"),
            )
        ]),
        Hoja("Mermas y salidas", ["Causa", "Movimientos", "Unidades", "Costo"],
             [[f["nombre"], f["movimientos"], f["unidades"], f["costo"]] for f in salidas["por_causa"]]
             + [["Sellado abierto (para cartas sueltas)", "", salidas["abierto_unidades"], salidas["abierto_costo"]]],
             pesos=["Costo"]),
        Hoja("Valor del inventario", ["Inventario", "Unidades", "A costo", "A precio de venta",
                                      "Unidades sin costo", "Sin costo a precio de venta"],
             [[nombre, f["unidades"], f["a_costo"], f["a_precio"], f["unidades_sin_costo"], f["a_precio_sin_costo"]]
              for nombre, f in _filas_valorizacion()],
             pesos=["A costo", "A precio de venta", "Sin costo a precio de venta"]),
        Hoja("Regla 70-30", ["Expansión", "Producto", "Vendidas", "Abiertas", "% vendido", "% abierto"],
             [[p.expansion.codigo if p.expansion else "", p.nombre, p.vendidas, p.abiertas,
               p.porcentaje_vendido, p.porcentaje_abierto] for p in consultas.reparto_sellado()]),
    ])
