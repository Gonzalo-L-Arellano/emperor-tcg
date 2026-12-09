from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from config.busqueda import buscar
from config.filtros import estado_pedido, fecha_valida
from config.paginacion import paginar
from cuentas.permisos import correo_verificado, solo_administrador, solo_personal

from . import horario
from .forms import AgendarForm, CartaBuscadaForm, CierreCompraForm, LineasTasacionFormSet
from .models import CartaBuscada, Cita, Compra
from .servicios import CompraError, agendar_cita, cartas_buscadas_vigentes, cerrar_cita, registrar_compra

POR_PAGINA = 30


# --- Público: «Se busca» ---


def se_busca(request):
    contexto = {
        "buscadas": cartas_buscadas_vigentes(), "seccion_tienda": "se_busca",
        "dias_visitas": _dias_de_atencion(), "hora_inicio": horario.HORA_INICIO, "hora_fin": horario.HORA_FIN,
    }
    return render(request, "compras/se_busca.html", contexto)


NOMBRES_DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]


def _dias_de_atencion():
    """«lunes a sábado» si los días son seguidos; si no, la lista: «lunes, miércoles y viernes»."""
    dias = sorted(horario.DIAS_DE_ATENCION)
    if len(dias) > 2 and dias == list(range(dias[0], dias[-1] + 1)):
        return f"{NOMBRES_DIAS[dias[0]]} a {NOMBRES_DIAS[dias[-1]]}"
    nombres = [NOMBRES_DIAS[d] for d in dias]
    return " y ".join([", ".join(nombres[:-1]), nombres[-1]]) if len(nombres) > 1 else nombres[0]


def como_vender(request):
    contexto = {
        "seccion_tienda": "se_busca", "dias": _dias_de_atencion(),
        "hora_inicio": horario.HORA_INICIO, "hora_fin": horario.HORA_FIN, "minutos": horario.MINUTOS_POR_CITA,
        "dias_para_agendar": horario.DIAS_PARA_AGENDAR,
    }
    return render(request, "compras/como_vender.html", contexto)


# --- Administrador: publicar cartas buscadas ---


@solo_administrador
def lista_buscadas(request):
    buscadas = CartaBuscada.objects.select_related("carta").order_by("-activa", "vigente_hasta")
    return render(request, "compras/lista_buscadas.html", {"buscadas": buscadas, "ahora": timezone.now()})


def _guardar_buscada(request, buscada, titulo):
    form = CartaBuscadaForm(request.POST or None, instance=buscada)
    if request.method == "POST" and form.is_valid():
        buscada = form.save(commit=False)
        if not buscada.pk:
            buscada.creada_por = request.user
        buscada.save()
        messages.success(request, f"Publicada: {buscada.carta}, hasta ${buscada.monto_maximo} por unidad.")
        return redirect("compras:lista_buscadas")
    return render(request, "compras/buscada_form.html", {"form": form, "titulo": titulo})


@solo_administrador
def crear_buscada(request):
    return _guardar_buscada(request, None, "Publicar carta buscada")


@solo_administrador
def editar_buscada(request, pk):
    buscada = get_object_or_404(CartaBuscada.objects.select_related("carta"), pk=pk)
    return _guardar_buscada(request, buscada, f"Editar {buscada.carta}")


@solo_administrador
@require_POST
def cambiar_estado_buscada(request, pk):
    """Retira (o vuelve a publicar) una carta buscada. Las visitas ya agendadas se mantienen."""
    buscada = get_object_or_404(CartaBuscada, pk=pk)
    buscada.activa = estado_pedido(request, buscada.activa)
    buscada.save(update_fields=["activa"])
    messages.success(request, f"{buscada.carta} {'publicada' if buscada.activa else 'retirada'}.")
    return redirect("compras:lista_buscadas")


# --- Cliente: agendar visita ---


@login_required
@correo_verificado
def agendar(request):
    buscadas = cartas_buscadas_vigentes()
    ocupados = set(
        Cita.objects.filter(estado=Cita.Estado.AGENDADA, fecha_hora__gte=timezone.now()).values_list(
            "fecha_hora", flat=True
        )
    )
    form = AgendarForm(request.POST or None, buscadas=buscadas, bloques=horario.bloques_disponibles(ocupados))
    if request.method == "GET" and request.GET.get("carta"):
        # Viene desde «Tengo esta carta»: se marca 1 unidad de esa carta
        form.initial[f"cantidad_{request.GET['carta']}"] = 1

    if request.method == "POST" and form.is_valid():
        datos = form.cleaned_data
        try:
            cita = agendar_cita(request.user, datos["fecha_hora"], form.items, datos["comentario"])
        except CompraError as error:
            messages.error(request, str(error))
        else:
            hora = timezone.localtime(cita.fecha_hora)
            messages.success(request, f"Visita agendada para el {hora:%d/%m} a las {hora:%H:%M}.")
            return redirect("compras:mis_citas")

    contexto = {"form": form, "buscadas": buscadas, "seccion_tienda": "se_busca"}
    return render(request, "compras/agendar.html", contexto)


@login_required
def mis_citas(request):
    citas = (
        Cita.objects.filter(cliente=request.user)
        .select_related("compra")
        .prefetch_related("items__carta_buscada__carta")
        .order_by("-fecha_hora")
    )
    pagina = paginar(request, citas, por_defecto=10)
    return render(request, "compras/mis_citas.html", {"pagina": pagina, "ahora": timezone.now()})


@login_required
@require_POST
def cancelar_mi_cita(request, pk):
    # Filtrado por dueño: cada cliente solo cancela sus propias visitas
    cita = Cita.objects.filter(pk=pk, cliente=request.user).first()
    if cita is None:
        messages.warning(request, "No encontramos esa visita entre las tuyas.")
        return redirect("compras:mis_citas")
    try:
        cerrar_cita(cita, Cita.Estado.CANCELADA, request.user)
    except CompraError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, "Visita cancelada.")
    return redirect("compras:mis_citas")


# --- Personal: agenda, tasación y registro de compras ---


@solo_personal
def agenda(request):
    inicio_de_hoy = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
    citas = Cita.objects.select_related("cliente").prefetch_related("items__carta_buscada__carta")
    contexto = {
        "proximas": citas.filter(estado=Cita.Estado.AGENDADA, fecha_hora__gte=inicio_de_hoy),
        "atrasadas": citas.filter(estado=Cita.Estado.AGENDADA, fecha_hora__lt=inicio_de_hoy),
        "pagina": paginar(request, citas.exclude(estado=Cita.Estado.AGENDADA)
                          .select_related("compra", "cerrada_por").order_by("-fecha_hora"), por_defecto=10),
    }
    return render(request, "compras/agenda.html", contexto)


@solo_personal
def tasar(request, pk):
    """Revisión de las cartas en la tienda: qué se compra, en qué estado y a qué precio."""
    cita = get_object_or_404(Cita.objects.select_related("cliente"), pk=pk)
    if cita.estado != Cita.Estado.AGENDADA:
        # Ya se atendió, canceló o marcó como no asistida (por ejemplo, se registró la compra dos veces)
        messages.info(request, f"La visita de {cita.cliente} ya se cerró ({cita.get_estado_display().lower()}).")
        return redirect("compras:agenda")
    items = list(cita.items.select_related("carta_buscada__carta"))
    # Una fila por copia: (ítem de la visita, número de copia). Las que superan lo que la tienda aún busca van desmarcadas.
    copias = [(item, numero) for item in items for numero in range(1, item.cantidad + 1)]
    iniciales = [
        {"comprar": numero <= item.carta_buscada.cantidad_pendiente, "estado": item.carta_buscada.estado_minimo,
         "precio_unitario": item.carta_buscada.monto_maximo}
        for item, numero in copias
    ]
    formset = LineasTasacionFormSet(request.POST or None, initial=iniciales)
    cierre = CierreCompraForm(request.POST or None)

    if request.method == "POST" and formset.is_valid() and cierre.is_valid():
        if len(formset.forms) != len(copias):
            messages.error(request, "El formulario no corresponde a esta visita. Vuelve a cargar la página.")
            return redirect("compras:tasar", cita.pk)
        lineas = _lineas_de_compra(copias, formset.forms)
        try:
            compra = registrar_compra(
                cita, lineas, cierre.cleaned_data["medio_pago"], request.user, cierre.cleaned_data["observacion"]
            )
        except CompraError as error:
            messages.error(request, str(error))
        else:
            messages.success(request, f"Compra {compra.folio} registrada. Las cartas ya están en el inventario.")
            return redirect("compras:detalle_compra", compra.pk)

    filas = [(item, numero, form) for (item, numero), form in zip(copias, formset.forms)]
    contexto = {"cita": cita, "filas": filas, "formset": formset, "cierre": cierre}
    return render(request, "compras/tasar.html", contexto)


def _lineas_de_compra(copias, formularios):
    """Convierte las copias marcadas en líneas para `registrar_compra`.

    Las copias de una misma carta con igual estado y precio se juntan en una línea (cantidad 2, 3…); las que
    difieren quedan en líneas separadas. El precio de venta de un estado nuevo basta con escribirlo en una copia.
    """
    lineas = {}
    precios_venta = {}
    for (item, _), form in zip(copias, formularios):
        datos = form.cleaned_data
        if not datos["comprar"]:
            continue
        clave = (item.pk, datos["estado"], datos["precio_unitario"])
        if clave in lineas:
            lineas[clave][1] += 1
        else:
            lineas[clave] = [item, 1, datos["estado"], datos["precio_unitario"]]
        if datos["precio_venta"]:
            precios_venta.setdefault((item.pk, datos["estado"]), datos["precio_venta"])
    return [
        (item, cantidad, estado, precio, precios_venta.get((item.pk, estado)))
        for item, cantidad, estado, precio in lineas.values()
    ]


@solo_personal
@require_POST
def cerrar_cita_personal(request, pk):
    """El cliente no vino, la visita se cancela o se atendió sin comprar nada."""
    cita = get_object_or_404(Cita, pk=pk)
    estado = request.POST.get("estado")
    try:
        cerrar_cita(cita, estado, request.user)
    except CompraError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, f"Visita marcada como «{Cita.Estado(estado).label}».")
    return redirect("compras:agenda")


@solo_personal
def lista_compras(request):
    compras = Compra.objects.select_related("cliente", "registrada_por")
    compras = buscar(compras, request.GET.get("busqueda", "")[:100], "folio", "cliente__username",
                     "cliente__first_name", "cliente__last_name", "cliente__apellido_materno", "cliente__email")
    medio = request.GET.get("medio_pago")
    if medio in Compra.MedioPago.values:
        compras = compras.filter(medio_pago=medio)
    desde = fecha_valida(request.GET.get("desde"))
    hasta = fecha_valida(request.GET.get("hasta"))
    if desde:
        compras = compras.filter(fecha__date__gte=desde)
    if hasta:
        compras = compras.filter(fecha__date__lte=hasta)
    contexto = {
        "pagina": paginar(request, compras),
        "medios": Compra.MedioPago.choices,
        "total_pagado": compras.aggregate(suma=Sum("total"))["suma"] or 0,
    }
    return render(request, "compras/lista_compras.html", contexto)


@solo_personal
def detalle_compra(request, pk):
    compra = get_object_or_404(Compra.objects.select_related("cliente", "registrada_por", "cita"), pk=pk)
    detalles = compra.detalles.select_related("stock_carta__carta")
    return render(request, "compras/detalle_compra.html", {"compra": compra, "detalles": detalles})
