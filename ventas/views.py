from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from cuentas.permisos import solo_administrador, solo_personal
from inventario.models import StockCarta, productos_de_tienda
from inventario.stock import StockInsuficiente

from . import carrito_pos
from .caja import CajaError, caja_cerrada, cerrar_caja, resumen_del_dia
from .forms import AgregarForm, AnularVentaForm, CierreCajaForm, ConfirmarVentaForm
from .models import CierreCaja, Venta
from .servicios import VentaError, anular_venta, crear_venta

POR_PAGINA = 50
MAX_RESULTADOS = 20


# --- POS ---


@solo_personal
def pos(request):
    busqueda = request.GET.get("busqueda", "").strip()
    productos = cartas = []
    if busqueda:
        productos = productos_de_tienda().filter(
            Q(nombre__icontains=busqueda) | Q(sku__icontains=busqueda), activo=True, stock__gt=0
        )[:MAX_RESULTADOS]
        cartas = StockCarta.objects.filter(
            Q(carta__nombre__icontains=busqueda) | Q(carta__codigo__icontains=busqueda),
            carta__activo=True, stock__gt=0,
        ).select_related("carta")[:MAX_RESULTADOS]

    lineas = [
        {"clave": carrito_pos.clave_de(item), "item": item, "cantidad": cantidad,
         "subtotal": item.precio * cantidad}
        for item, cantidad in carrito_pos.lineas(request)
    ]
    contexto = {
        "busqueda": busqueda,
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


@solo_personal
def lista_ventas(request):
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
    if request.GET.get("desde"):
        ventas = ventas.filter(fecha__date__gte=request.GET["desde"])
    if request.GET.get("hasta"):
        ventas = ventas.filter(fecha__date__lte=request.GET["hasta"])

    pagadas = ventas.filter(estado=Venta.Estado.PAGADA)
    contexto = {
        "pagina": Paginator(ventas, POR_PAGINA).get_page(request.GET.get("pagina")),
        "cantidad_pagadas": pagadas.count(),
        "monto_pagadas": pagadas.aggregate(suma=Sum("total"))["suma"] or 0,
        "estados": Venta.Estado.choices,
        "canales": Venta.Canal.choices,
        "medios": Venta.MedioPago.choices,
    }
    return render(request, "ventas/lista_ventas.html", contexto)


@solo_personal
def detalle_venta(request, pk):
    venta = get_object_or_404(Venta.objects.select_related("vendedor", "cliente", "anulada_por"), pk=pk)
    return render(request, "ventas/comprobante.html", {"venta": venta, "detalles": venta.detalles.all()})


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


# --- Cliente ---


@login_required
def mis_compras(request):
    compras = Venta.objects.filter(cliente=request.user)
    pagina = Paginator(compras, POR_PAGINA).get_page(request.GET.get("pagina"))
    return render(request, "ventas/mis_compras.html", {"pagina": pagina})


@login_required
def detalle_compra(request, pk):
    # Filtrado por dueño: un cliente solo ve sus propias compras
    venta = get_object_or_404(Venta, pk=pk, cliente=request.user)
    return render(request, "ventas/comprobante.html", {"venta": venta, "detalles": venta.detalles.all()})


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
    return render(request, "ventas/lista_cierres.html", {"pagina": pagina})


@solo_administrador
@require_POST
def reabrir_caja(request, pk):
    """Borra el cierre para que se pueda seguir vendiendo y cerrar de nuevo (solo cierres de hoy)."""
    cierre = get_object_or_404(CierreCaja, pk=pk, fecha=timezone.localdate())
    cierre.delete()
    messages.success(request, "Caja reabierta. Recuerda cerrarla de nuevo al terminar el día.")
    return redirect("ventas:pos")
