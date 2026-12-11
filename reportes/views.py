from datetime import timedelta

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


def _periodos_rapidos(hoy):
    """Botones de periodos usuales: (nombre, desde, hasta)."""
    inicio_mes = hoy.replace(day=1)
    fin_mes_anterior = inicio_mes - timedelta(days=1)
    return [
        ("Hoy", hoy, hoy),
        ("Últimos 7 días", hoy - timedelta(days=6), hoy),
        ("Este mes", inicio_mes, hoy),
        ("Mes anterior", fin_mes_anterior.replace(day=1), fin_mes_anterior),
        ("Este año", hoy.replace(month=1, day=1), hoy),
    ]


def _filas_valorizacion():
    valor = consultas.valorizacion_inventario()
    return [("Sellado", valor["sellado"]), ("Cartas sueltas", valor["cartas"])]


@solo_administrador
def panel(request):
    """Reportes del dueño para un periodo (por defecto, el mes actual)."""
    form, desde, hasta = _periodo(request)
    hoy = PeriodoForm.periodo_por_defecto()[1]

    contexto = {
        "form": form,
        "desde": desde,
        "hasta": hasta,
        "periodos": _periodos_rapidos(hoy),
        "ventas": consultas.resumen_ventas(desde, hasta),
        "por_dia": consultas.ventas_por_dia(desde, hasta),
        "mas_vendidos": consultas.mas_vendidos(desde, hasta),
        "egresos": consultas.egresos(desde, hasta),
        "compras": consultas.resumen_compras(desde, hasta),
        "margen": consultas.margen_bruto(desde, hasta),
        "salidas": consultas.salidas_de_stock(desde, hasta),
        "valorizacion_filas": _filas_valorizacion(),
        "sellado": consultas.reparto_sellado(),
    }
    return render(request, "reportes/panel.html", contexto)


@solo_administrador
def exportar(request):
    """Los mismos reportes del periodo, en un Excel con una hoja por reporte y los mismos nombres del panel."""
    _, desde, hasta = _periodo(request)
    periodo = f"{desde:%d/%m/%Y} al {hasta:%d/%m/%Y}"
    filtros = [f"Periodo: {periodo}"]
    ventas = consultas.resumen_ventas(desde, hasta)
    egresos = consultas.egresos(desde, hasta)
    margen = consultas.margen_bruto(desde, hasta)
    salidas = consultas.salidas_de_stock(desde, hasta)
    total = margen["total"]
    resumen = [
        ["Ingresos por ventas (con IVA)", ventas["total"], f"{ventas['cantidad']} ventas pagadas"],
        ["IVA de las ventas (19%)", ventas["iva"], "Se paga al SII; no es de la tienda"],
        ["Ingresos netos (sin IVA)", ventas["neto"], ""],
        ["Ticket promedio (con IVA)", ventas["ticket_promedio"], ""],
        ["Descuentos otorgados", ventas["descuentos"], ""],
        ["Costo de ventas", total["costo"], f"{total['unidades']} unidades con costo registrado"],
        ["Margen bruto", total["margen"], f"{total['porcentaje']}% de los ingresos netos con costo"],
        ["Egresos: compras a clientes", egresos["compras_clientes"], f"{egresos['cantidad_compras']} compras"],
        ["Egresos: recepciones de proveedores", egresos["proveedores"], f"{egresos['cantidad_recepciones']} recepciones"],
        ["Egresos totales", egresos["total"], ""],
        ["Mermas y salidas (a costo)", salidas["costo"], f"{salidas['unidades']} unidades"],
    ]
    hojas = [
        Hoja("Resumen", ["Concepto", "Monto", "Detalle"], resumen, pesos=["Monto"],
             titulo_largo=f"Resumen del periodo {periodo}", filtros=filtros),
        Hoja("Ingresos por canal", ["Canal", "Ventas", "Ingresos (con IVA)"],
             [[Venta.Canal(f["canal"]).label, f["cantidad"], f["total"]] for f in ventas["por_canal"]],
             pesos=["Ingresos (con IVA)"], totales=["Ventas", "Ingresos (con IVA)"], filtros=filtros),
        Hoja("Ingresos por medio de pago", ["Medio de pago", "Ventas", "Ingresos (con IVA)"],
             [[f["nombre"], f["cantidad"], f["total"]] for f in ventas["por_medio"]],
             pesos=["Ingresos (con IVA)"], totales=["Ventas", "Ingresos (con IVA)"], filtros=filtros),
        Hoja("Ingresos por día", ["Día", "Ventas", "Ingresos (con IVA)"],
             [[f["dia"], f["cantidad"], f["total"]] for f in consultas.ventas_por_dia(desde, hasta)],
             pesos=["Ingresos (con IVA)"], totales=["Ventas", "Ingresos (con IVA)"], filtros=filtros),
        Hoja("Más vendidos", ["Producto o carta", "Unidades", "Ingresos (con IVA)"],
             [[f["descripcion"], f["unidades"], f["total"]] for f in consultas.mas_vendidos(desde, hasta, limite=50)],
             pesos=["Ingresos (con IVA)"], titulo_largo="Los 50 más vendidos (por unidades)", filtros=filtros),
        Hoja("Margen bruto", ["Tipo", "Unidades con costo", "Ingresos (con IVA)", "IVA", "Ingresos netos",
                              "Costo de ventas", "Margen bruto", "Margen bruto (%)", "Unidades sin costo",
                              "Ingresos sin costo (con IVA)"],
             [[nombre, m["unidades"], m["ingreso"], m["iva"], m["neto"], m["costo"], m["margen"],
               m["porcentaje"] / 100, m["unidades_sin_costo"], m["ingreso_sin_costo"]]
              for nombre, m in (("Sellado", margen["sellado"]), ("Cartas sueltas", margen["cartas"]),
                                ("Total", margen["total"]))],
             pesos=["Ingresos (con IVA)", "IVA", "Ingresos netos", "Costo de ventas", "Margen bruto",
                    "Ingresos sin costo (con IVA)"], porcentajes=["Margen bruto (%)"],
             titulo_largo="Margen bruto = ingresos netos (sin IVA) − costo de ventas", filtros=filtros),
        Hoja("Mermas y salidas", ["Causa", "Movimientos", "Unidades", "Costo"],
             [[f["nombre"], f["movimientos"], f["unidades"], f["costo"]] for f in salidas["por_causa"]],
             pesos=["Costo"], totales=["Movimientos", "Unidades", "Costo"],
             titulo_largo=f"Mermas y salidas · Sellado abierto para cartas: {salidas['abierto_unidades']} u., "
                          f"costo ${salidas['abierto_costo']:,}".replace(",", "."), filtros=filtros),
        Hoja("Valor del inventario", ["Inventario", "Unidades", "Valor a costo", "Valor a precio de venta",
                                      "Unidades sin costo", "Sin costo, a precio de venta"],
             [[nombre, f["unidades"], f["a_costo"], f["a_precio"], f["unidades_sin_costo"], f["a_precio_sin_costo"]]
              for nombre, f in _filas_valorizacion()],
             pesos=["Valor a costo", "Valor a precio de venta", "Sin costo, a precio de venta"],
             totales=["Unidades", "Valor a costo", "Valor a precio de venta"], titulo_largo="Valor del inventario hoy"),
        Hoja("Regla 70-30", ["Expansión", "Producto", "Vendidas", "Abiertas", "% vendido", "% abierto"],
             [[p.expansion.codigo if p.expansion else "", p.nombre, p.vendidas, p.abiertas,
               p.porcentaje_vendido / 100, p.porcentaje_abierto / 100] for p in consultas.reparto_sellado()],
             porcentajes=["% vendido", "% abierto"],
             titulo_largo="Regla 70/30 del sellado (desde que se ingresó; meta 70% vendido, 30% abierto)"),
    ]
    return respuesta_excel(f"reportes_{desde:%Y-%m-%d}_al_{hasta:%Y-%m-%d}", hojas)
