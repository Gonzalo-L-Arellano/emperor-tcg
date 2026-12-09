from django.contrib import messages
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from config.paginacion import OPCIONES_GRILLA, paginar
from cuentas.permisos import solo_administrador, solo_personal
from ventas import caja

from .forms import InscribirForm, SuspenderForm, TorneoForm
from .models import Torneo, torneos_inscritos
from .servicios import (
    TorneoError, actualizar_torneo, calcular_premios, cerrar_inscripciones, crear_torneo, guardar_reparto,
    inscribir_en_tienda, registrar_resultados, suspender_torneo,
)


def _es_personal(usuario):
    return usuario.is_authenticated and (usuario.es_administrador or usuario.es_vendedor)


# --- Público ---


def lista_torneos(request):
    """Cartelera pública: por defecto los próximos; en la pestaña «Anteriores», los ya jugados con resultados."""
    torneos = Torneo.objects.select_related("producto_inscripcion", "premio_producto").exclude(
        estado=Torneo.Estado.SUSPENDIDO
    )
    ahora = timezone.now()
    proximos = torneos.filter(fecha_hora__gte=ahora).exclude(estado=Torneo.Estado.FINALIZADO).order_by("fecha_hora")
    anteriores = torneos.filter(Q(fecha_hora__lt=ahora) | Q(estado=Torneo.Estado.FINALIZADO)).order_by("-fecha_hora")
    vista = "anteriores" if request.GET.get("ver") == "anteriores" else "proximos"
    lista = anteriores if vista == "anteriores" else proximos
    contexto = {
        "vista": vista,
        "pagina": paginar(request, lista, por_defecto=12, opciones=OPCIONES_GRILLA),
        "total_proximos": proximos.count(),
        "total_anteriores": anteriores.count(),
        "ids_inscritos": torneos_inscritos(request.user),  # la tarjeta muestra «Ya inscrito»
    }
    return render(request, "torneos/lista_torneos.html", contexto)


def premios_por_posicion(torneo, inscritos):
    """[(posición, porcentaje, sobres)] si hubiera `inscritos` jugadores (mismo cálculo del cierre)."""
    reparto = dict(torneo.reparto.values_list("posicion", "porcentaje"))
    total = inscritos * torneo.sobres_por_jugador
    premios = calcular_premios(total, reparto, set(reparto))
    return [(posicion, porcentaje, premios.get(posicion, 0)) for posicion, porcentaje in sorted(reparto.items())]


def detalle_torneo(request, pk):
    torneo = get_object_or_404(Torneo.objects.select_related("producto_inscripcion", "premio_producto"), pk=pk)
    if torneo.estado == Torneo.Estado.SUSPENDIDO and not _es_personal(request.user):
        messages.info(request, "Ese torneo fue suspendido.")
        return redirect("torneos:lista_torneos")
    inscritos = torneo.inscripciones_pagadas().count()
    usuario = request.user
    contexto = {
        "torneo": torneo,
        "inscritos": inscritos,
        "premios_actuales": premios_por_posicion(torneo, inscritos) if torneo.sobres_por_jugador else [],
        "premios_llenos": premios_por_posicion(torneo, torneo.cupos) if torneo.sobres_por_jugador else [],
        "resultados": torneo.inscripciones_pagadas().filter(posicion__isnull=False).order_by("posicion"),
        "es_personal": _es_personal(usuario),
        "ya_inscrito": usuario.is_authenticated and torneo.inscripciones_pagadas().filter(jugador=usuario).exists(),
    }
    return render(request, "torneos/detalle_torneo.html", contexto)


# --- Gestión (personal) ---


@solo_personal
def gestionar_torneo(request, pk, form_inscribir=None):
    torneo = get_object_or_404(Torneo.objects.select_related("producto_inscripcion", "premio_producto"), pk=pk)
    inscripciones = torneo.inscripciones_pagadas().order_by("posicion", "fecha")
    inscritos = len(inscripciones)
    contexto = {
        "torneo": torneo,
        "inscripciones": inscripciones,
        "inscritos": inscritos,
        "form_inscribir": form_inscribir or InscribirForm(),
        "reparto": torneo.reparto.all(),
        "premios_actuales": premios_por_posicion(torneo, inscritos) if torneo.sobres_por_jugador else [],
        "total_premios": inscritos * torneo.sobres_por_jugador,
        "recaudado": inscritos * torneo.precio_inscripcion,
        "caja_abierta": caja.estado_caja() == caja.ABIERTA,
    }
    return render(request, "torneos/gestionar_torneo.html", contexto)


@solo_personal
@require_POST
def inscribir(request, pk):
    torneo = get_object_or_404(Torneo, pk=pk)
    form = InscribirForm(request.POST)
    if not form.is_valid():
        return gestionar_torneo(request, pk, form_inscribir=form)
    try:
        inscripcion = inscribir_en_tienda(
            torneo, request.user, form.cleaned_data["medio_pago"], jugador=form.cleaned_data["usuario"],
            nombre_jugador=form.cleaned_data["nombre_jugador"], id_bandai=form.cleaned_data["id_bandai"],
        )
    except TorneoError as error:
        form.add_error(None, str(error))
        return gestionar_torneo(request, pk, form_inscribir=form)
    messages.success(request, f"{inscripcion.nombre} inscrito. Venta {inscripcion.venta.folio}.")
    return redirect("torneos:gestionar_torneo", pk=pk)


# --- Administración ---


@solo_administrador
def crear(request):
    if request.method == "POST":
        form = TorneoForm(request.POST)
        if form.is_valid():
            with transaction.atomic():
                torneo = crear_torneo(form.datos_torneo(), form.cleaned_data["precio"], request.user)
                guardar_reparto(torneo, form.porcentajes())
            messages.success(request, f"Torneo {torneo.nombre} creado.")
            return redirect("torneos:gestionar_torneo", pk=torneo.pk)
    else:
        form = TorneoForm()
    return render(request, "torneos/torneo_form.html", {"form": form, "titulo": "Nuevo torneo"})


@solo_administrador
def editar(request, pk):
    torneo = get_object_or_404(Torneo, pk=pk)
    if torneo.estado != Torneo.Estado.ABIERTO:
        messages.error(request, "Solo se puede editar un torneo con inscripciones abiertas.")
        return redirect("torneos:gestionar_torneo", pk=pk)

    if request.method == "POST":
        form = TorneoForm(request.POST, instance=torneo)
        if form.is_valid():
            try:
                with transaction.atomic():
                    actualizar_torneo(torneo, form.cleaned_data["cupos"], form.cleaned_data["precio"], request.user)
                    otros = [campo for campo in TorneoForm.Meta.fields if campo != "cupos"]
                    form.instance.save(update_fields=otros)
                    guardar_reparto(torneo, form.porcentajes())
            except TorneoError as error:
                form.add_error("cupos", str(error))
            else:
                messages.success(request, "Torneo actualizado.")
                return redirect("torneos:gestionar_torneo", pk=pk)
    else:
        form = TorneoForm(instance=torneo)
    return render(request, "torneos/torneo_form.html", {"form": form, "titulo": f"Editar {torneo.nombre}"})


@solo_administrador
@require_POST
def cerrar(request, pk):
    torneo = get_object_or_404(Torneo, pk=pk)
    try:
        torneo = cerrar_inscripciones(torneo, request.user)
    except TorneoError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, f"Inscripciones cerradas. Premios apartados: {torneo.premios_apartados}.")
    return redirect("torneos:gestionar_torneo", pk=pk)


@solo_administrador
@require_POST
def resultados(request, pk):
    """Recibe pos_<id de inscripción> = posición (vacío = sin posición)."""
    torneo = get_object_or_404(Torneo, pk=pk)
    posiciones = {}
    for clave, valor in request.POST.items():
        if clave.startswith("pos_") and valor.strip():
            id_inscripcion, posicion = clave[4:], valor.strip()
            if not (id_inscripcion.isdigit() and posicion.isdigit()):
                messages.error(request, "Las posiciones deben ser números enteros.")
                return redirect("torneos:gestionar_torneo", pk=pk)
            posiciones[int(id_inscripcion)] = int(posicion)
    try:
        registrar_resultados(torneo, posiciones)
    except TorneoError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, "Resultados registrados.")
    return redirect("torneos:gestionar_torneo", pk=pk)


@solo_administrador
def suspender(request, pk):
    torneo = get_object_or_404(Torneo, pk=pk)
    if request.method == "POST":
        form = SuspenderForm(request.POST)
        if form.is_valid():
            try:
                suspender_torneo(torneo, request.user, form.texto_motivo())
            except TorneoError as error:
                messages.error(request, str(error))
            else:
                messages.success(request, "Torneo suspendido. Inscripciones anuladas y premios devueltos al inventario. "
                                          "Registra en Reembolsos cómo se devolvió el dinero de cada inscripción pagada.")
            return redirect("torneos:gestionar_torneo", pk=pk)
    else:
        form = SuspenderForm()
    contexto = {"torneo": torneo, "form": form, "inscritos": torneo.inscripciones_pagadas().count()}
    return render(request, "torneos/suspender_torneo.html", contexto)
