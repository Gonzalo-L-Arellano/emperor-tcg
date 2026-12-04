from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from config.excel import Hoja, respuesta_excel
from config.filtros import fecha_valida, filtrar_ids
from cuentas.models import Usuario
from cuentas.permisos import solo_administrador, solo_personal
from inventario.models import productos_vendibles, stocks_vendibles
from inventario.stock import StockInsuficiente

from . import carrito_pos
from . import caja
from .caja import CajaError, caja_cerrada, cerrar_caja, resumen_del_dia
from .forms import AgregarForm, AnularVentaForm, CierreCajaForm, ConfirmarVentaForm
from .models import CierreCaja, DetalleVenta, ReaperturaCaja, Venta, ventas_con_retiro
from .servicios import (
    VentaError, anular_venta, crear_venta, marcar_entregada, marcar_lista_para_retiro, marcar_reembolsada,
)

POR_PAGINA = 50
MAX_RESULTADOS = 20


# --- POS ---


@solo_personal
def pos(request):
    busqueda = request.GET.get("busqueda", "").strip()
    productos = cartas = []
    escaneado = None
    if busqueda.isdigit():
        # Lector de código de barras: escribe el código y presiona Enter. Si coincide exacto, se
        # muestra solo ese producto con el botón Agregar enfocado (otro Enter lo suma al carrito).
        escaneado = productos_vendibles().filter(codigo_barras=busqueda).first()
    if escaneado:
        productos = [escaneado] if escaneado.stock > 0 else []
        if not productos:
            messages.warning(request, f"{escaneado} no tiene stock.")
    elif busqueda:
        productos = productos_vendibles().filter(
            Q(nombre__icontains=busqueda) | Q(sku__icontains=busqueda) | Q(codigo_barras=busqueda), stock__gt=0
        )[:MAX_RESULTADOS]
        cartas = stocks_vendibles().filter(
            Q(carta__nombre__icontains=busqueda) | Q(carta__codigo__icontains=busqueda), stock__gt=0,
        ).select_related("carta")[:MAX_RESULTADOS]

    lineas = [
        {"clave": carrito_pos.clave_de(item), "item": item, "cantidad": cantidad,
         "subtotal": item.precio * cantidad}
        for item, cantidad in carrito_pos.lineas(request)
    ]
    contexto = {
        "busqueda": busqueda,
        "escaneado": escaneado,
        "productos": productos,
        "cartas": cartas,
        "lineas": lineas,
        "subtotal": sum(linea["subtotal"] for linea in lineas),
        "form": ConfirmarVentaForm(),
        "caja_cerrada": caja_cerrada(),
    }
    return render(request, "ventas/pos.html", contexto)


@solo_personal
@require_POST
def pos_agregar(request):
    form = AgregarForm(request.POST)
    item = None
    if form.is_valid():
        item = carrito_pos.obtener_item(form.cleaned_data["tipo"], form.cleaned_data["item_id"])
    if item is None:
        messages.error(request, "El ítem no existe o no está disponible.")
        return redirect("ventas:pos")

    carrito = carrito_pos.leer(request)
    clave = carrito_pos.clave_de(item)
    cantidad = carrito.get(clave, 0) + form.cleaned_data["cantidad"]
    if cantidad > item.stock:
        messages.error(request, f"Solo hay {item.stock} unidades disponibles.")
    else:
        carrito[clave] = cantidad
        carrito_pos.guardar(request, carrito)
    return redirect("ventas:pos")


@solo_personal
@require_POST
def pos_quitar(request):
    carrito = carrito_pos.leer(request)
    carrito.pop(request.POST.get("clave", ""), None)
    carrito_pos.guardar(request, carrito)
    return redirect("ventas:pos")


@solo_personal
@require_POST
def pos_vaciar(request):
    carrito_pos.vaciar(request)
    return redirect("ventas:pos")


@solo_personal
@require_POST
def pos_confirmar(request):
    form = ConfirmarVentaForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Revise el medio de pago y el descuento.")
        return redirect("ventas:pos")

    try:
        venta = crear_venta(
            carrito_pos.lineas(request),
            request.user,
            canal=Venta.Canal.POS,
            medio_pago=form.cleaned_data["medio_pago"],
            descuento=form.cleaned_data["descuento"],
            cliente_nombre=form.cleaned_data["cliente_nombre"],
        )
    except (StockInsuficiente, VentaError) as error:
        messages.error(request, str(error))
        return redirect("ventas:pos")

    carrito_pos.vaciar(request)
    messages.success(request, f"Venta {venta.folio} registrada.")
    return redirect("ventas:detalle_venta", pk=venta.pk)


# --- Ventas (personal) ---


def _ventas_filtradas(request):
    """Ventas según los filtros de la lista (los usa también la exportación a Excel)."""
    ventas = Venta.objects.select_related("vendedor", "cliente")

    busqueda = request.GET.get("busqueda", "").strip()
    if busqueda:
        ventas = ventas.filter(
            Q(folio__icontains=busqueda) | Q(cliente_nombre__icontains=busqueda)
            | Q(cliente__username__icontains=busqueda)
        )
    for campo in ("estado", "canal", "medio_pago"):
        valor = request.GET.get(campo)
        if valor:
            ventas = ventas.filter(**{campo: valor})
    ventas = filtrar_ids(ventas, request, "vendedor")
    desde = fecha_valida(request.GET.get("desde"))  # fecha mal escrita = sin filtro
    hasta = fecha_valida(request.GET.get("hasta"))
    if desde:
        ventas = ventas.filter(fecha__date__gte=desde)
    if hasta:
        ventas = ventas.filter(fecha__date__lte=hasta)
    return ventas


@solo_personal
def lista_ventas(request):
    ventas = _ventas_filtradas(request)
    pagadas = ventas.filter(estado=Venta.Estado.PAGADA)
    contexto = {
        "pagina": Paginator(ventas, POR_PAGINA).get_page(request.GET.get("pagina")),
        "cantidad_pagadas": pagadas.count(),
        "monto_pagadas": pagadas.aggregate(suma=Sum("total"))["suma"] or 0,
        "estados": Venta.Estado.choices,
        "canales": Venta.Canal.choices,
        "medios": Venta.MedioPago.choices,
        "vendedores": Usuario.objects.filter(
            rol__in=[Usuario.Rol.ADMINISTRADOR, Usuario.Rol.VENDEDOR]
        ).order_by("username"),
    }
    return render(request, "ventas/lista_ventas.html", contexto)


@solo_administrador
def exportar_ventas(request):
    """Las ventas filtradas en Excel: una hoja con las ventas y otra con el detalle de cada una."""
    ventas = list(_ventas_filtradas(request).select_related("preparada_por", "entregada_por").order_by("fecha"))
    filas_ventas = [
        [v.folio, v.fecha, v.get_canal_display(), v.get_estado_display(), v.nombre_cliente or "",
         v.vendedor.username if v.vendedor else "", v.get_medio_pago_display(), v.descuento, v.neto, v.iva, v.total,
         v.preparada_por.username if v.preparada_por else "", v.entregada_por.username if v.entregada_por else ""]
        for v in ventas
    ]
    detalles = DetalleVenta.objects.filter(venta__in=ventas).select_related("venta").order_by("venta__fecha", "pk")
    filas_detalle = [
        [d.venta.folio, d.venta.fecha, d.venta.get_estado_display(), d.descripcion, d.cantidad, d.precio_unitario, d.subtotal]
        for d in detalles
    ]
    return respuesta_excel("ventas", [
        Hoja("Ventas", ["Folio", "Fecha", "Canal", "Estado", "Cliente", "Vendedor", "Medio de pago",
                        "Descuento", "Neto", "IVA", "Total", "Preparó (retiro)", "Entregó (retiro)"], filas_ventas, pesos=["Descuento", "Neto", "IVA", "Total"]),
        Hoja("Detalle", ["Folio", "Fecha", "Estado", "Producto o carta", "Cantidad", "Precio unitario", "Subtotal"],
             filas_detalle, pesos=["Precio unitario", "Subtotal"]),
    ])


@solo_personal
def detalle_venta(request, pk):
    venta = get_object_or_404(
        Venta.objects.select_related(
            "vendedor", "cliente", "anulada_por", "preparada_por", "entregada_por", "reembolsada_por"
        ), pk=pk
    )
    return render(request, "ventas/comprobante.html", _contexto_comprobante(venta))


def _contexto_comprobante(venta):
    return {
        "venta": venta,
        "solicitud_pendiente": venta.solicitudes.filter(estado="PENDIENTE").first(),
        "detalles": venta.detalles.all(),
        "con_retiro": ventas_con_retiro().filter(pk=venta.pk).exists(),
    }


@solo_administrador
def anular(request, pk):
    venta = get_object_or_404(Venta, pk=pk)

    if request.method == "POST":
        form = AnularVentaForm(request.POST)
        if form.is_valid():
            try:
                anular_venta(venta, request.user, form.cleaned_data["motivo"])
            except VentaError as error:
                messages.error(request, str(error))
            else:
                messages.success(request, f"Venta {venta.folio} anulada. Stock repuesto.")
            return redirect("ventas:detalle_venta", pk=venta.pk)
    else:
        form = AnularVentaForm()

    return render(request, "ventas/anular_venta.html", {"venta": venta, "form": form})


# --- Retiro en tienda y reembolsos (ventas web) ---


@solo_personal
def retiros(request):
    por_entregar = ventas_con_retiro().filter(estado=Venta.Estado.PAGADA, entregada=False)
    contexto = {
        "por_entregar": por_entregar.select_related("cliente", "preparada_por").order_by("fecha"),
        "entregadas": ventas_con_retiro().filter(entregada=True)
        .select_related("cliente", "preparada_por", "entregada_por").order_by("-fecha_entrega")[:20],
    }
    return render(request, "ventas/retiros.html", contexto)


@solo_personal
@require_POST
def marcar_lista(request, pk):
    venta = get_object_or_404(ventas_con_retiro(), pk=pk)
    try:
        marcar_lista_para_retiro(venta, request.user)
    except VentaError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, f"Venta {venta.folio} lista para retiro.")
    return redirect("ventas:retiros")


@solo_personal
@require_POST
def entregar(request, pk):
    venta = get_object_or_404(ventas_con_retiro(), pk=pk)
    try:
        marcar_entregada(venta, request.user)
    except VentaError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, f"Venta {venta.folio} entregada.")
    return redirect("ventas:retiros")


@solo_administrador
def reembolsos(request):
    con_reembolso = Venta.objects.filter(requiere_reembolso=True).select_related("cliente")
    contexto = {
        "pendientes": con_reembolso.filter(reembolsada=False).order_by("fecha_anulacion"),
        "realizados": con_reembolso.filter(reembolsada=True)
        .select_related("reembolsada_por").order_by("-fecha_reembolso")[:20],
    }
    return render(request, "ventas/reembolsos.html", contexto)


@solo_administrador
@require_POST
def reembolsar(request, pk):
    venta = get_object_or_404(Venta, pk=pk)
    try:
        marcar_reembolsada(venta, request.user)
    except VentaError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, f"Reembolso de la venta {venta.folio} registrado.")
    return redirect("ventas:reembolsos")


# --- Cliente ---


@login_required
def mis_compras(request):
    compras = Venta.objects.filter(cliente=request.user)
    pagina = Paginator(compras, POR_PAGINA).get_page(request.GET.get("pagina"))
    # Compras de la página que se retiran en tienda (para mostrar en qué va el retiro)
    con_retiro = set(ventas_con_retiro().filter(pk__in=[venta.pk for venta in pagina]).values_list("pk", flat=True))
    return render(request, "ventas/mis_compras.html", {"pagina": pagina, "con_retiro": con_retiro})


@login_required
def detalle_compra(request, pk):
    # Filtrado por dueño: un cliente solo ve sus propias compras. Si el número no es suyo (o no existe),
    # se avisa sin revelar si existe y se vuelve a su lista.
    venta = Venta.objects.filter(pk=pk, cliente=request.user).first()
    if venta is None:
        messages.warning(request, "No encontramos esa compra entre las tuyas.")
        return redirect("ventas:mis_compras")
    return render(request, "ventas/comprobante.html", _contexto_comprobante(venta))


# --- Cierre de caja ---


@solo_personal
def cierre_caja(request):
    """Resumen del día y formulario para cerrar la caja de hoy."""
    hoy = timezone.localdate()
    cierre = CierreCaja.objects.filter(fecha=hoy).first()
    if cierre:
        return redirect("ventas:detalle_cierre", pk=cierre.pk)

    if request.method == "POST":
        form = CierreCajaForm(request.POST)
        if form.is_valid():
            try:
                cierre = cerrar_caja(request.user, **form.cleaned_data)
            except CajaError as error:
                form.add_error(None, str(error))
            else:
                messages.success(request, "Caja cerrada.")
                return redirect("ventas:detalle_cierre", pk=cierre.pk)
    else:
        form = CierreCajaForm()

    contexto = {"fecha": hoy, "resumen": resumen_del_dia(hoy), "form": form}
    return render(request, "ventas/cierre_caja.html", contexto)


@solo_personal
def detalle_cierre(request, pk):
    cierre = get_object_or_404(CierreCaja.objects.select_related("usuario"), pk=pk)
    # El vendedor solo ve el cierre de hoy; el historial es del administrador
    if not request.user.es_administrador and cierre.fecha != timezone.localdate():
        raise PermissionDenied
    return render(request, "ventas/detalle_cierre.html", {"cierre": cierre, "hoy": timezone.localdate()})


@solo_administrador
def lista_cierres(request):
    pagina = Paginator(CierreCaja.objects.select_related("usuario"), POR_PAGINA).get_page(request.GET.get("pagina"))
    reaperturas = ReaperturaCaja.objects.select_related("usuario", "cerrado_por")[:20]
    return render(request, "ventas/lista_cierres.html", {"pagina": pagina, "reaperturas": reaperturas})


@solo_administrador
@require_POST
def reabrir_caja(request, pk):
    """Reabre la caja de hoy con motivo; queda registrado quién la reabrió (ventas/caja.py)."""
    cierre = CierreCaja.objects.filter(pk=pk).first()
    if cierre is None:
        messages.info(request, "La caja ya estaba abierta.")  # por ejemplo, el botón se presionó dos veces
        return redirect("ventas:pos")
    try:
        caja.reabrir_caja(cierre, request.user, request.POST.get("motivo", ""))
    except caja.CajaError as error:
        messages.error(request, str(error))
        return redirect("ventas:detalle_cierre", pk=cierre.pk)
    messages.success(request, "Caja reabierta. Recuerda cerrarla de nuevo al terminar el día.")
    return redirect("ventas:pos")
