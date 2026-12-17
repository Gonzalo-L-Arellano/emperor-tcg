from django.contrib import messages
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from compras.models import Cita
from config.busqueda import buscar as buscar_texto
from config.excel import Hoja, describir_filtros, respuesta_excel
from config.paginacion import paginar
from cuentas.models import Usuario
from cuentas.permisos import solo_administrador, solo_personal
from inventario.models import MovimientoStock
from torneos.models import Torneo
from ventas.models import Venta

from . import consultas
from .forms import CorreccionMovimientoForm, MotivoSolicitudForm, ResolverSolicitudForm
from .models import Solicitud
from .solicitudes import (
    SolicitudError, aprobar, movimiento_corregible, rechazar, solicitar_anulacion, solicitar_correccion_movimiento,
)


@solo_personal
def inicio(request):
    """Primera página del personal al iniciar sesión."""
    contexto = {
        "hoy": consultas.resumen_de_hoy(),
        "agenda": consultas.agenda_de_hoy(),
        "ultimas_ventas": Venta.objects.filter(estado=Venta.Estado.PAGADA)
        .select_related("cliente").order_by("-fecha")[:6],
        "reembolsos": consultas.reembolsos_pendientes().count() if request.user.es_administrador else 0,
    }
    return render(request, "gestion/inicio.html", contexto)


@solo_personal
def clientes(request):
    texto = request.GET.get("q", "").strip()[:100]
    contexto = {"pagina": paginar(request, consultas.clientes(texto)), "texto": texto}
    return render(request, "gestion/clientes.html", contexto)


@solo_personal
def buscar_clientes(request):
    """Sugerencias para el buscador de clientes del POS y de la inscripción a torneos (JSON)."""
    texto = request.GET.get("q", "").strip()[:100]
    clientes = consultas.sugerencias_de_clientes(texto) if len(texto) >= 2 else []
    return JsonResponse({"clientes": clientes})


@solo_administrador
def exportar_clientes(request):
    """Clientes (con la búsqueda aplicada) y su resumen de compras. Datos personales: solo administrador."""
    lista = consultas.clientes(request.GET.get("q", "").strip())
    filas = [
        [c.username, c.get_full_name(), c.email, c.telefono, c.date_joined, "Sí" if c.is_active else "No",
         c.cantidad_compras, c.total_comprado, c.ultima_compra]
        for c in lista
    ]
    return respuesta_excel("clientes", [Hoja(
        "Clientes", ["Usuario", "Nombre", "Correo", "Teléfono", "Cliente desde", "Activo",
                     "Compras pagadas", "Total comprado", "Última compra"],
        filas, pesos=["Total comprado"], totales=["Compras pagadas", "Total comprado"],
        titulo_largo="Clientes y sus compras pagadas", filtros=describir_filtros(request),
    )])


@solo_personal
def detalle_cliente(request, pk):
    cliente = get_object_or_404(Usuario, pk=pk, rol=Usuario.Rol.CLIENTE)
    contexto = {
        "cliente": cliente,
        "resumen": consultas.clientes().get(pk=cliente.pk),
        "ventas": cliente.compras.order_by("-fecha")[:20],
        "citas": cliente.citas.select_related("cerrada_por").order_by("-fecha_hora")
        .prefetch_related("items__carta_buscada__carta")[:10],
        "compras_tienda": cliente.ventas_a_la_tienda.order_by("-fecha")[:10],
        "inscripciones": cliente.inscripciones.select_related("torneo", "venta").order_by("-torneo__fecha_hora")[:10],
        "deseos": cliente.deseos.select_related("carta").order_by("-fecha"),
        "visitas_pendientes": cliente.citas.filter(estado=Cita.Estado.AGENDADA).count(),
    }
    return render(request, "gestion/detalle_cliente.html", contexto)


@solo_personal
def buscar(request):
    """Buscador del encabezado: un folio exacto abre su ficha; lo demás lista resultados."""
    texto = request.GET.get("q", "").strip()
    if not texto:
        return redirect("gestion:inicio")
    resultado = consultas.buscar(texto)
    if resultado["directo"]:
        url, pk = resultado["directo"]
        return redirect(reverse(url, args=[pk]))
    return render(request, "gestion/buscar.html", {"texto": texto, "busqueda_general": texto, **resultado})


@solo_personal
def torneos(request):
    """Todos los torneos (también finalizados y suspendidos), para gestionarlos."""
    lista = Torneo.objects.select_related("producto_inscripcion").order_by("-fecha_hora")
    lista = buscar_texto(lista, request.GET.get("q", "")[:100], "nombre", "formato")
    estado = request.GET.get("estado")
    if estado in Torneo.Estado.values:
        lista = lista.filter(estado=estado)
    contexto = {"pagina": paginar(request, lista), "estados": Torneo.Estado.choices}
    return render(request, "gestion/torneos.html", contexto)


# --- Solicitudes de corrección (vendedor → administrador) ---


@solo_administrador
def solicitudes(request):
    lista = Solicitud.objects.select_related(
        "solicitante", "revisada_por", "venta", "movimiento__producto", "movimiento__stock_carta__carta"
    )
    estado = request.GET.get("estado", Solicitud.Estado.PENDIENTE)  # «todas» no filtra
    if estado in Solicitud.Estado.values:
        lista = lista.filter(estado=estado)
    contexto = {
        "pagina": paginar(request, lista),
        "estados": Solicitud.Estado.choices,
        "estado": estado,
        "form": ResolverSolicitudForm(),
    }
    return render(request, "gestion/solicitudes.html", contexto)


@solo_administrador
@require_POST
def resolver_solicitud(request, pk):
    solicitud = get_object_or_404(Solicitud, pk=pk)
    form = ResolverSolicitudForm(request.POST)
    comentario = form.cleaned_data["comentario"] if form.is_valid() else ""
    try:
        if request.POST.get("accion") == "aprobar":
            solicitud = aprobar(solicitud, request.user, comentario)
            messages.success(request, f"Solicitud {solicitud.folio} aprobada: el cambio quedó aplicado.")
        else:
            solicitud = rechazar(solicitud, request.user, comentario)
            messages.success(request, f"Solicitud {solicitud.folio} rechazada.")
    except SolicitudError as error:
        messages.error(request, str(error))
    return redirect("gestion:solicitudes")


@solo_personal
def mis_solicitudes(request):
    if request.user.es_administrador:
        return redirect("gestion:solicitudes")
    lista = Solicitud.objects.filter(solicitante=request.user).select_related(
        "revisada_por", "venta", "movimiento__producto", "movimiento__stock_carta__carta"
    )
    return render(request, "gestion/mis_solicitudes.html", {"pagina": paginar(request, lista)})


@solo_personal
@require_POST
def solicitar_anulacion_venta(request, pk):
    venta = get_object_or_404(Venta, pk=pk)
    form = MotivoSolicitudForm(request.POST)
    if not form.is_valid():
        messages.error(request, " ".join(form.errors["motivo"]))
        return redirect("ventas:detalle_venta", pk=venta.pk)
    try:
        solicitud = solicitar_anulacion(venta, request.user, form.cleaned_data["motivo"])
    except SolicitudError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, f"Solicitud {solicitud.folio} enviada: el administrador revisará la anulación.")
    return redirect("ventas:detalle_venta", pk=venta.pk)


@solo_personal
def solicitar_correccion(request, pk):
    movimiento = get_object_or_404(
        MovimientoStock.objects.select_related("producto", "stock_carta__carta"), pk=pk
    )
    volver = (
        reverse("inventario:movimiento_producto", args=[movimiento.producto_id]) if movimiento.producto_id
        else reverse("inventario:movimiento_carta", args=[movimiento.stock_carta_id])
    )
    if not request.user.es_vendedor or not movimiento_corregible(movimiento, request.user):
        messages.warning(request, "Ese movimiento no se puede corregir con una solicitud.")
        return redirect(volver)
    if request.method == "POST":
        form = CorreccionMovimientoForm(request.POST)
        if form.is_valid():
            try:
                solicitud = solicitar_correccion_movimiento(
                    movimiento, request.user, form.cleaned_data["cantidad_correcta"], form.cleaned_data["motivo"]
                )
            except SolicitudError as error:
                form.add_error(None, str(error))
            else:
                messages.success(request, f"Solicitud {solicitud.folio} enviada: el administrador revisará la corrección.")
                return redirect(volver)
    else:
        form = CorreccionMovimientoForm()
    return render(request, "gestion/solicitar_correccion.html", {"form": form, "movimiento": movimiento, "volver": volver})
