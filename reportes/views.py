from django.shortcuts import render

from cuentas.permisos import solo_administrador

from . import consultas
from .forms import PeriodoForm


@solo_administrador
def panel(request):
    """Reportes del dueño para un periodo (por defecto, el mes actual)."""
    desde, hasta = PeriodoForm.periodo_por_defecto()
    form = PeriodoForm(request.GET or {"desde": desde, "hasta": hasta})
    if form.is_valid():
        desde, hasta = form.cleaned_data["desde"], form.cleaned_data["hasta"]

    contexto = {
        "form": form,
        "desde": desde,
        "hasta": hasta,
        "ventas": consultas.resumen_ventas(desde, hasta),
        "por_dia": consultas.ventas_por_dia(desde, hasta),
        "mas_vendidos": consultas.mas_vendidos(desde, hasta),
        "compras": consultas.resumen_compras(desde, hasta),
        "ganancia": consultas.ganancia_cartas(desde, hasta),
        "sellado": consultas.reparto_sellado(),
    }
    return render(request, "reportes/panel.html", contexto)
