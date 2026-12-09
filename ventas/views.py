from datetime import timedelta
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from config.busqueda import buscar
from config.excel import Hoja, describir_filtros, respuesta_excel
from config.filtros import fecha_valida, filtrar_ids
from config.paginacion import paginar
from cuentas.models import Usuario
from cuentas.permisos import solo_administrador, solo_personal
from inventario.models import productos_vendibles, stocks_vendibles
from inventario.stock import StockInsuficiente

from . import caja, carrito_pos
from .caja import CajaError
from .forms import (
    AbrirCajaForm, AgregarForm, AnularVentaForm, CierreCajaForm, ConfirmarVentaForm, MovimientoCajaForm, ReembolsoForm,
)
from .models import AperturaCaja, CierreCaja, DetalleVenta, MovimientoCaja, ReaperturaCaja, Venta, ventas_con_retiro
from .servicios import (
    VentaError, anular_venta, crear_venta, marcar_entregada, marcar_lista_para_retiro, marcar_reembolsada,
)

MAX_RESULTADOS = 20


# --- POS ---


def _buscar_en_pos(busqueda):
    """Productos y cartas con stock que calzan con lo escrito. Un código de barras exacto devuelve solo ese producto."""
    if busqueda.isdigit():
        # Lector de código de barras: escribe el código y presiona Enter. Si coincide exacto, se
        # muestra solo ese producto con el botón Agregar enfocado (otro Enter lo suma al carrito).
        escaneado = productos_vendibles().filter(codigo_barras=busqueda).first()
        if escaneado:
            return [escaneado] if escaneado.stock > 0 else [], [], escaneado
    if not busqueda:
        return [], [], None
    productos = buscar(productos_vendibles().filter(stock__gt=0), busqueda, "nombre", "sku", "codigo_barras")
    cartas = buscar(stocks_vendibles().filter(stock__gt=0), busqueda, "carta__codigo", "carta__nombre", "estado")
    return list(productos[:MAX_RESULTADOS]), list(cartas.select_related("carta")[:MAX_RESULTADOS]), None


@solo_personal
def pos(request):
    busqueda = request.GET.get("busqueda", "").strip()[:100]
    productos, cartas, escaneado = _buscar_en_pos(busqueda)
    if escaneado and not productos:
        messages.warning(request, f"{escaneado} no tiene stock.")
    contexto_resultados = {
        "busqueda": busqueda, "escaneado": escaneado, "productos": productos, "cartas": cartas,
        # Volviendo de agregar o de cambiar el carrito: la búsqueda queda seleccionada para escribir o escanear otra
        "mantener_busqueda": request.GET.get("seguir") == "1",
    }
    # Búsqueda mientras se escribe (static/js/pos.js): solo la tabla de resultados
    if request.GET.get("parcial") == "1":
        return render(request, "ventas/_resultados_pos.html", contexto_resultados)

    lineas = [
        {"clave": carrito_pos.clave_de(item), "item": item, "cantidad": cantidad,
         "subtotal": item.precio * cantidad}
        for item, cantidad in carrito_pos.lineas(request)
    ]
    estado = caja.estado_caja()
    contexto = {
        **contexto_resultados,
        "lineas": lineas,
        "subtotal": sum(linea["subtotal"] for linea in lineas),
        "form": ConfirmarVentaForm(),
        "estado_caja": estado,
        "caja_cerrada": estado == caja.CERRADA,
        "form_abrir": AbrirCajaForm(initial={"efectivo_inicial": caja.fondo_sugerido()}),
    }
    return render(request, "ventas/pos.html", contexto)


def _volver_al_pos(request):
    """Vuelve al POS conservando la búsqueda, así los resultados siguen a la vista para seguir agregando
    (ej. varios sobres). La búsqueda se reemplaza al escribir o escanear otra cosa."""
    busqueda = request.POST.get("busqueda", "").strip()[:100]
    if not busqueda:
        return redirect("ventas:pos")
    return redirect(f"{reverse('ventas:pos')}?{urlencode({'busqueda': busqueda, 'seguir': '1'})}")


@solo_personal
@require_POST
def pos_agregar(request):
    form = AgregarForm(request.POST)
    item = None
    if form.is_valid():
        item = carrito_pos.obtener_item(form.cleaned_data["tipo"], form.cleaned_data["item_id"])
    if item is None:
        messages.error(request, "El ítem no existe o no está disponible.")
        return _volver_al_pos(request)

    carrito = carrito_pos.leer(request)
    clave = carrito_pos.clave_de(item)
    cantidad = carrito.get(clave, 0) + form.cleaned_data["cantidad"]
    if cantidad > item.stock:
        messages.error(request, f"Solo hay {item.stock} unidades disponibles.")
    else:
        carrito[clave] = cantidad
        carrito_pos.guardar(request, carrito)
        messages.success(request, f"Agregado: {item} × {form.cleaned_data['cantidad']} (en el carrito: {cantidad}).")
    return _volver_al_pos(request)


@solo_personal
@require_POST
def pos_cantidad(request):
    """Botones − y + del carrito del POS: deja la línea con la cantidad pedida (0 la quita)."""
    carrito = carrito_pos.leer(request)
    clave = request.POST.get("clave", "")
    cantidad = request.POST.get("cantidad", "")
    if clave not in carrito or not cantidad.isdigit():
        return _volver_al_pos(request)
    cantidad = int(cantidad)
    tipo, _, pk = clave.partition("-")
    item = carrito_pos.obtener_item(tipo, pk)
    if item is None or cantidad == 0:
        carrito.pop(clave, None)
    elif cantidad > item.stock:
        messages.error(request, f"Solo hay {item.stock} unidades disponibles.")
    else:
        carrito[clave] = cantidad
    carrito_pos.guardar(request, carrito)
    return _volver_al_pos(request)


@solo_personal
@require_POST
def pos_quitar(request):
    carrito = carrito_pos.leer(request)
    carrito.pop(request.POST.get("clave", ""), None)
    carrito_pos.guardar(request, carrito)
    return _volver_al_pos(request)


@solo_personal
@require_POST
def pos_vaciar(request):
    carrito_pos.vaciar(request)
    return _volver_al_pos(request)


@solo_personal
@require_POST
def pos_confirmar(request):
    form = ConfirmarVentaForm(request.POST)
    if not form.is_valid():
        errores = " ".join(error for lista in form.errors.values() for error in lista)
        messages.error(request, f"Revisa los datos del pago. {errores}")
        return redirect("ventas:pos")

    try:
        venta = crear_venta(
            carrito_pos.lineas(request),
            request.user,
            canal=Venta.Canal.POS,
            medio_pago=form.cleaned_data["medio_pago"],
            descuento=form.cleaned_data["descuento"],
            cliente=form.cleaned_data["cliente"],
            cliente_nombre=form.cleaned_data["cliente_nombre"],
            efectivo_recibido=form.cleaned_data["efectivo_recibido"],
        )
    except (StockInsuficiente, VentaError) as error:
        messages.error(request, str(error))
        return redirect("ventas:pos")

    carrito_pos.vaciar(request)
    if venta.vuelto:
        messages.success(request, f"Venta {venta.folio} registrada. Vuelto: ${venta.vuelto:,}.".replace(",", "."))
    else:
        messages.success(request, f"Venta {venta.folio} registrada.")
    return redirect("ventas:detalle_venta", pk=venta.pk)


# --- Ventas (personal) ---


def _ventas_filtradas(request):
    """Ventas según los filtros de la lista (los usa también la exportación a Excel)."""
    ventas = Venta.objects.select_related("vendedor", "cliente")
    ventas = buscar(
        ventas, request.GET.get("busqueda", "")[:100], "folio", "cliente_nombre", "cliente__username",
        "cliente__first_name", "cliente__last_name", "cliente__apellido_materno", "cliente__email",
    )
    for campo, opciones in (("estado", Venta.Estado), ("canal", Venta.Canal), ("medio_pago", Venta.MedioPago)):
        valor = request.GET.get(campo)
        if valor in opciones.values:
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
        "pagina": paginar(request, ventas),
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
         v.vendedor.username if v.vendedor else "", v.get_medio_pago_display(), v.subtotal, v.descuento, v.neto, v.iva,
         v.total, v.get_medio_reembolso_display() if v.reembolsada else ("Pendiente" if v.requiere_reembolso else ""),
         v.preparada_por.username if v.preparada_por else "", v.entregada_por.username if v.entregada_por else ""]
        for v in ventas
    ]
    detalles = DetalleVenta.objects.filter(venta__in=ventas).select_related("venta").order_by("venta__fecha", "pk")
    filas_detalle = [
        [d.venta.folio, d.venta.fecha, d.venta.get_estado_display(), d.descripcion, d.cantidad, d.precio_unitario,
         d.subtotal]
        for d in detalles
    ]
    filtros = describir_filtros(request)
    return respuesta_excel("ventas", [
        Hoja("Ventas", ["Folio", "Fecha", "Canal", "Estado", "Cliente", "Vendedor", "Medio de pago", "Subtotal",
                        "Descuento", "Neto (sin IVA)", "IVA", "Total", "Devolución", "Preparó (retiro)", "Entregó (retiro)"],
             filas_ventas, pesos=["Subtotal", "Descuento", "Neto (sin IVA)", "IVA", "Total"],
             totales=["Subtotal", "Descuento", "Neto (sin IVA)", "IVA", "Total"],
             titulo_largo="Ventas (montos con IVA incluido, salvo el neto)", filtros=filtros),
        Hoja("Detalle", ["Folio", "Fecha", "Estado", "Producto o carta", "Cantidad", "Precio unitario", "Subtotal"],
             filas_detalle, pesos=["Precio unitario", "Subtotal"], totales=["Cantidad", "Subtotal"],
             titulo_largo="Detalle de las ventas", filtros=filtros),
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
        "inscripcion": getattr(venta, "inscripcion", None),
    }


@solo_administrador
def anular(request, pk):
    venta = get_object_or_404(Venta, pk=pk)
    if venta.estado == Venta.Estado.ANULADA:
        messages.info(request, f"La venta {venta.folio} ya estaba anulada.")
        return redirect("ventas:detalle_venta", pk=venta.pk)

    if request.method == "POST":
        form = AnularVentaForm(request.POST, venta=venta)
        if form.is_valid():
            try:
                anular_venta(venta, request.user, form.cleaned_data["motivo"], form.cleaned_data.get("devolucion"))
            except VentaError as error:
                form.add_error(None, str(error))
            else:
                venta.refresh_from_db()
                if venta.reembolsada:
                    messages.success(request, f"Venta {venta.folio} anulada, stock repuesto y dinero devuelto "
                                              f"({venta.get_medio_reembolso_display().lower()}).")
                elif venta.requiere_reembolso:
                    messages.success(request, f"Venta {venta.folio} anulada y stock repuesto. La devolución quedó pendiente en Reembolsos.")
                else:
                    messages.success(request, f"Venta {venta.folio} anulada.")
                return redirect("ventas:detalle_venta", pk=venta.pk)
    else:
        form = AnularVentaForm(venta=venta)

    return render(request, "ventas/anular_venta.html", {"venta": venta, "form": form})


# --- Retiro en tienda y reembolsos (ventas web) ---

ESTADOS_RETIRO = [("preparar", "Por preparar"), ("lista", "Lista para retiro"), ("entregada", "Entregada")]


@solo_personal
def retiros(request):
    """Pedidos web que se retiran en la tienda: por preparar, listos y entregados, con filtros."""
    pedidos = ventas_con_retiro().filter(estado=Venta.Estado.PAGADA).select_related(
        "cliente", "preparada_por", "entregada_por"
    )
    conteo = {
        "preparar": pedidos.filter(entregada=False, fecha_lista_retiro__isnull=True).count(),
        "lista": pedidos.filter(entregada=False, fecha_lista_retiro__isnull=False).count(),
    }
    estado = request.GET.get("estado", "pendientes")
    if estado == "preparar":
        pedidos = pedidos.filter(entregada=False, fecha_lista_retiro__isnull=True).order_by("fecha")
    elif estado == "lista":
        pedidos = pedidos.filter(entregada=False, fecha_lista_retiro__isnull=False).order_by("fecha_lista_retiro")
    elif estado == "entregada":
        pedidos = pedidos.filter(entregada=True).order_by("-fecha_entrega")
    elif estado == "todos":
        pedidos = pedidos.order_by("-fecha")
    else:
        estado = "pendientes"
        pedidos = pedidos.filter(entregada=False).order_by("fecha")
    pedidos = buscar(pedidos, request.GET.get("busqueda", "")[:100], "folio", "cliente__username",
                     "cliente__first_name", "cliente__last_name", "cliente__apellido_materno", "cliente__email")
    desde = fecha_valida(request.GET.get("desde"))
    hasta = fecha_valida(request.GET.get("hasta"))
    if desde:
        pedidos = pedidos.filter(fecha__date__gte=desde)
    if hasta:
        pedidos = pedidos.filter(fecha__date__lte=hasta)
    contexto = {"pagina": paginar(request, pedidos), "estado": estado, "conteo": conteo}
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
        messages.success(request, f"Pedido {venta.folio} listo para retiro: se avisó al cliente por correo.")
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
        messages.success(request, f"Pedido {venta.folio} entregado.")
    return redirect("ventas:retiros")


@solo_administrador
def reembolsos(request):
    """Ventas anuladas a las que hay que devolverles el dinero (pendientes) y las ya devueltas."""
    con_reembolso = Venta.objects.filter(requiere_reembolso=True).select_related("cliente", "reembolsada_por")
    pendientes = list(con_reembolso.filter(reembolsada=False).order_by("fecha_anulacion"))
    for venta in pendientes:
        venta.form_reembolso = ReembolsoForm(venta=venta, prefix=f"r{venta.pk}")
    realizados = buscar(
        con_reembolso.filter(reembolsada=True).order_by("-fecha_reembolso"), request.GET.get("busqueda", "")[:100],
        "folio", "cliente_nombre", "cliente__username", "cliente__first_name", "cliente__last_name",
    )
    medio = request.GET.get("medio")
    if medio in Venta.MedioReembolso.values:
        realizados = realizados.filter(medio_reembolso=medio)
    contexto = {
        "pendientes": pendientes,
        "pagina": paginar(request, realizados),
        "medios": Venta.MedioReembolso.choices,
        "estado_caja": caja.estado_caja(),
    }
    return render(request, "ventas/reembolsos.html", contexto)


@solo_administrador
@require_POST
def reembolsar(request, pk):
    venta = get_object_or_404(Venta, pk=pk)
    medio = None  # sin elegir: la forma habitual (transferencia en la web, el mismo medio en el local)
    if f"r{venta.pk}-medio" in request.POST:
        form = ReembolsoForm(request.POST, venta=venta, prefix=f"r{venta.pk}")
        if not form.is_valid():
            messages.error(request, "Elige cómo se devolvió el dinero.")
            return redirect("ventas:reembolsos")
        medio = form.cleaned_data["medio"]
    try:
        marcar_reembolsada(venta, request.user, medio)
    except VentaError as error:
        messages.error(request, str(error))
    else:
        venta.refresh_from_db()
        messages.success(request, f"Devolución de {venta.folio} registrada ({venta.get_medio_reembolso_display().lower()}).")
    return redirect("ventas:reembolsos")


# --- Cliente ---


@login_required
def mis_compras(request):
    compras = Venta.objects.filter(cliente=request.user).prefetch_related("inscripcion__torneo")
    pagina = paginar(request, compras, por_defecto=10)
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


# --- Caja: apertura, ingresos y retiros, cierre e historial ---


@solo_personal
def caja_del_dia(request):
    """La caja de hoy: si no está abierta, se abre; si está abierta, el arqueo en vivo, ingresos/retiros y cerrar."""
    hoy = timezone.localdate()
    estado = caja.estado_caja(hoy)
    if estado == caja.CERRADA:
        cierre = CierreCaja.objects.get(fecha=hoy)
        return redirect("ventas:detalle_cierre", pk=cierre.pk)
    contexto = {
        "fecha": hoy,
        "estado": estado,
        "resumen": caja.resumen_del_dia(hoy),
        "movimientos": caja.libro_de_caja(hoy, hoy),
        "reaperturas": ReaperturaCaja.objects.filter(fecha_caja=hoy).select_related("usuario"),
        "form_abrir": AbrirCajaForm(initial={"efectivo_inicial": caja.fondo_sugerido()}),
    }
    return render(request, "ventas/caja.html", contexto)


@solo_personal
@require_POST
def abrir_caja(request):
    form = AbrirCajaForm(request.POST)
    if not form.is_valid():
        errores = " ".join(error for lista in form.errors.values() for error in lista)
        messages.error(request, f"No se pudo abrir la caja. {errores}")
    else:
        try:
            apertura = caja.abrir_caja(request.user, form.cleaned_data["efectivo_inicial"], form.cleaned_data["observacion"])
        except CajaError as error:
            messages.error(request, str(error))
        else:
            messages.success(request, f"Caja abierta con ${apertura.efectivo_inicial:,} de fondo.".replace(",", "."))
    destino = request.POST.get("volver")
    return redirect("ventas:pos" if destino == "pos" else "ventas:caja")


@solo_personal
def movimiento_caja(request, tipo):
    """Registrar un ingreso o un retiro de efectivo (ej. el dueño saca plata, se agrega sencillo)."""
    tipo = tipo.upper()
    if tipo not in MovimientoCaja.Tipo.values:
        return redirect("ventas:caja")
    if caja.estado_caja() != caja.ABIERTA:
        messages.warning(request, "La caja de hoy no está abierta.")
        return redirect("ventas:caja")

    if request.method == "POST":
        form = MovimientoCajaForm(request.POST, tipo=tipo)
        if form.is_valid():
            try:
                movimiento = caja.registrar_movimiento_caja(
                    request.user, tipo, form.cleaned_data["motivo"], form.cleaned_data["monto"], form.cleaned_data["detalle"]
                )
            except CajaError as error:
                form.add_error(None, str(error))
            else:
                messages.success(request, f"{movimiento.get_tipo_display()} de ${movimiento.monto:,} registrado.".replace(",", "."))
                return redirect("ventas:caja")
    else:
        form = MovimientoCajaForm(tipo=tipo)
    contexto = {
        "form": form, "tipo": tipo, "ingreso": tipo == MovimientoCaja.Tipo.INGRESO,
        "disponible": caja.efectivo_disponible(),
    }
    return render(request, "ventas/movimiento_caja.html", contexto)


@solo_personal
def cierre_caja(request):
    """Arqueo y cierre de la caja de hoy. El efectivo contado viene con lo que el sistema espera."""
    hoy = timezone.localdate()
    estado = caja.estado_caja(hoy)
    if estado == caja.CERRADA:
        return redirect("ventas:detalle_cierre", pk=CierreCaja.objects.get(fecha=hoy).pk)
    if estado == caja.SIN_ABRIR:
        messages.warning(request, "La caja de hoy no se ha abierto: no hay nada que cerrar.")
        return redirect("ventas:caja")

    resumen = caja.resumen_del_dia(hoy)
    if request.method == "POST":
        form = CierreCajaForm(request.POST)
        if form.is_valid():
            try:
                cierre = caja.cerrar_caja(request.user, form.cleaned_data["efectivo_contado"], form.cleaned_data["observacion"])
            except CajaError as error:
                form.add_error(None, str(error))
            else:
                messages.success(request, "Caja cerrada.")
                return redirect("ventas:detalle_cierre", pk=cierre.pk)
    else:
        form = CierreCajaForm(initial={"efectivo_contado": resumen["efectivo_esperado"]})

    contexto = {"fecha": hoy, "resumen": resumen, "form": form, "billetes": [20000, 10000, 5000, 2000, 1000],
                "monedas": [500, 100, 50, 10]}
    return render(request, "ventas/cierre_caja.html", contexto)


@solo_personal
def detalle_cierre(request, pk):
    cierre = get_object_or_404(CierreCaja.objects.select_related("usuario"), pk=pk)
    # El vendedor solo ve el cierre de hoy; el historial es del administrador
    if not request.user.es_administrador and cierre.fecha != timezone.localdate():
        raise PermissionDenied
    contexto = {
        "cierre": cierre,
        "hoy": timezone.localdate(),
        "apertura": AperturaCaja.objects.filter(fecha=cierre.fecha).select_related("usuario").first(),
        "movimientos": caja.libro_de_caja(cierre.fecha, cierre.fecha),
    }
    return render(request, "ventas/detalle_cierre.html", contexto)


@solo_administrador
def lista_cierres(request):
    cierres = CierreCaja.objects.select_related("usuario")
    desde = fecha_valida(request.GET.get("desde"))
    hasta = fecha_valida(request.GET.get("hasta"))
    if desde:
        cierres = cierres.filter(fecha__gte=desde)
    if hasta:
        cierres = cierres.filter(fecha__lte=hasta)
    if request.GET.get("diferencia") == "con":
        cierres = cierres.exclude(diferencia=0)
    reaperturas = ReaperturaCaja.objects.select_related("usuario", "cerrado_por")[:20]
    return render(request, "ventas/lista_cierres.html", {"pagina": paginar(request, cierres), "reaperturas": reaperturas})


@solo_administrador
def libro_caja(request):
    """Libro de caja: cada entrada y salida de efectivo entre dos fechas (por defecto, los últimos 7 días)."""
    hoy = timezone.localdate()
    desde = fecha_valida(request.GET.get("desde")) or hoy - timedelta(days=6)
    hasta = fecha_valida(request.GET.get("hasta")) or hoy
    if desde > hasta:
        desde, hasta = hasta, desde
    filas = caja.libro_de_caja(desde, hasta)
    tipo = request.GET.get("tipo", "")
    if tipo:
        filas = [fila for fila in filas if fila["clase"] == tipo]
    if "exportar" in request.GET:
        return respuesta_excel(f"libro_de_caja_{desde:%Y-%m-%d}_al_{hasta:%Y-%m-%d}", [Hoja(
            "Libro de caja", ["Fecha", "Movimiento", "Detalle", "Folio", "Entrada", "Salida", "Usuario"],
            [[f["fecha"], f["tipo"], f["detalle"], f["referencia"], f["entrada"] or None, f["salida"] or None, f["usuario"]]
             for f in reversed(filas)],
            pesos=["Entrada", "Salida"], totales=["Entrada", "Salida"],
            titulo_largo=f"Libro de caja del {desde:%d/%m/%Y} al {hasta:%d/%m/%Y}", filtros=describir_filtros(request),
        )])
    contexto = {
        "pagina": paginar(request, filas),
        "desde": desde,
        "hasta": hasta,
        "entradas": sum(fila["entrada"] for fila in filas),
        "salidas": sum(fila["salida"] for fila in filas),
        "tipos": [("apertura", "Aperturas"), ("venta", "Ventas en efectivo"), ("ingreso", "Ingresos"),
                  ("retiro", "Retiros"), ("devolucion", "Devoluciones"), ("compra", "Compras a clientes"),
                  ("cierre", "Cierres")],
    }
    return render(request, "ventas/libro_caja.html", contexto)


@solo_administrador
@require_POST
def reabrir_caja(request, pk):
    """Reabre la caja de hoy con motivo; queda registrado quién la reabrió (ventas/caja.py)."""
    cierre = CierreCaja.objects.filter(pk=pk).first()
    if cierre is None:
        messages.info(request, "La caja ya estaba abierta.")  # por ejemplo, el botón se presionó dos veces
        return redirect("ventas:caja")
    try:
        caja.reabrir_caja(cierre, request.user, request.POST.get("motivo", ""))
    except CajaError as error:
        messages.error(request, str(error))
        return redirect("ventas:detalle_cierre", pk=cierre.pk)
    messages.success(request, "Caja reabierta. Recuerda cerrarla de nuevo al terminar el día.")
    return redirect("ventas:caja")
