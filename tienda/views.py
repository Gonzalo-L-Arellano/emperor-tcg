from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods, require_POST

from config.busqueda import buscar
from config.filtros import filtrar_ids
from config.paginacion import OPCIONES_GRILLA, paginar
from cuentas.permisos import correo_verificado
from inventario import precios
from inventario.models import (
    Carta, Expansion, StockCarta, categorias_de_tienda, productos_de_tienda, q_expansion_vendible,
)
from inventario.stock import StockInsuficiente
from torneos.models import Inscripcion, Torneo
from torneos.servicios import TorneoError, inscribir_web
from ventas.servicios import crear_venta_pendiente, describir

from . import carrito, webpay
from .consultas import cartas_del_catalogo, estados_con_stock, productos_disponibles
from .deseos import agregar_deseo, deseos_con_disponibilidad, quitar_deseo
from .forms import AgregarForm, CambiarCantidadForm
from .models import Deseo, ItemCarrito, PagoWebpay

POR_PAGINA = 24

# Órdenes del catálogo: valor que llega por GET -> campos de order_by (lo que no esté aquí se ignora)
OPCIONES_ORDEN = [
    ("nuevas", "Más nuevas"), ("precio_menor", "Menor precio"), ("precio_mayor", "Mayor precio"), ("nombre", "Nombre"),
]
ORDEN_CARTAS = {
    "nuevas": ("-fecha_creacion", "-pk"),
    "precio_menor": ("precio_desde", "codigo"),
    "precio_mayor": ("-precio_desde", "codigo"),
    "nombre": ("nombre", "codigo"),
}
ORDEN_SELLADO = {
    "nuevas": ("-fecha_creacion", "-pk"),
    "precio_menor": ("precio", "nombre"),
    "precio_mayor": ("-precio", "nombre"),
    "nombre": ("nombre", "pk"),
}


# --- Cartas sueltas ---


def catalogo_cartas(request):
    incluir_agotadas = request.GET.get("agotadas") == "1"
    # La búsqueda va antes de sumar el stock (sin tildes ni mayúsculas: config/busqueda.py)
    cartas = cartas_del_catalogo(incluir_agotadas, buscar_texto=request.GET.get("q", "")[:100]).select_related("expansion")
    cartas = filtrar_ids(cartas, request, "expansion")
    for campo in ("rareza", "tipo", "color"):
        valor = request.GET.get(campo)
        if valor:
            cartas = cartas.filter(**{campo: valor})
    cartas = cartas.order_by(*ORDEN_CARTAS.get(request.GET.get("orden"), ORDEN_CARTAS["nuevas"]))

    contexto = {
        "pagina": paginar(request, cartas, por_defecto=POR_PAGINA, opciones=OPCIONES_GRILLA),
        "expansiones": Expansion.objects.filter(q_expansion_vendible()),
        "rarezas": Carta.Rareza.choices,
        "tipos": Carta.Tipo.choices,
        "colores": Carta.Color.choices,
        "opciones_orden": OPCIONES_ORDEN,
        "incluir_agotadas": incluir_agotadas,
        "seccion_tienda": "cartas",
    }
    return render(request, "tienda/catalogo_cartas.html", contexto)


def detalle_carta(request, pk):
    carta = get_object_or_404(Carta.objects.select_related("expansion"), pk=pk, activo=True)
    en_deseos = request.user.is_authenticated and Deseo.objects.filter(cliente=request.user, carta=carta).exists()
    estados = list(estados_con_stock(carta))
    # ?estado=NM: se llegó escaneando el QR de la etiqueta de la vitrina (inventario:precio_publico)
    escaneado = request.GET.get("estado", "")
    if escaneado not in StockCarta.Estado.values:
        escaneado = ""
    # La carta de esa etiqueta ya se vendió, pero quedan otros estados
    vendido = bool(escaneado and estados) and escaneado not in [stock.estado for stock in estados]
    contexto = {
        "carta": carta, "estados": estados, "en_deseos": en_deseos, "seccion_tienda": "cartas",
        "estado_escaneado": escaneado, "escaneado_vendido": StockCarta.Estado(escaneado).label if vendido else "",
        # Gráfico del precio en el tiempo (sin costos: eso es solo para el dueño)
        "datos_grafico": precios.datos_grafico(carta) if carta.vendible else None,
        "estado_grafico": escaneado or (estados[0].estado if estados else "NM"),
    }
    return render(request, "tienda/detalle_carta.html", contexto)


# --- Respuestas para los botones del catálogo (static/js/interfaz.js) ---


def _es_ajax(request):
    """El botón se envió sin recargar la página: se responde con JSON en vez de redirigir."""
    return request.headers.get("x-requested-with") == "XMLHttpRequest"


def _volver(request, por_defecto):
    """Vuelve a la página desde donde se presionó el botón (si es de este sitio) o a `por_defecto`."""
    destino = request.POST.get("siguiente", "")
    if destino and url_has_allowed_host_and_scheme(destino, allowed_hosts={request.get_host()},
                                                   require_https=request.is_secure()):
        return redirect(destino)
    return redirect(por_defecto)


# --- Lista de deseos ---


@login_required
def mis_deseos(request):
    contexto = {"deseos": deseos_con_disponibilidad(request.user)}
    return render(request, "tienda/mis_deseos.html", contexto)


@login_required
@require_POST
def agregar_a_deseos(request, pk):
    carta = get_object_or_404(Carta, pk=pk, activo=True)
    deseo = agregar_deseo(request.user, carta)
    if deseo.esperando_stock:
        mensaje = f"{carta.nombre} quedó en tu lista de deseos. Te avisaremos por correo cuando llegue."
    else:
        mensaje = f"{carta.nombre} quedó en tu lista de deseos."
    if _es_ajax(request):
        return JsonResponse({"ok": True, "en_deseos": True, "mensaje": mensaje})
    messages.success(request, mensaje)
    return _volver(request, reverse("tienda:detalle_carta", args=[carta.pk]))


@login_required
@require_POST
def quitar_de_deseos(request, pk):
    carta = get_object_or_404(Carta, pk=pk)
    quitar_deseo(request.user, carta)
    mensaje = f"{carta.nombre} salió de tu lista de deseos."
    if _es_ajax(request):
        return JsonResponse({"ok": True, "en_deseos": False, "mensaje": mensaje})
    messages.success(request, mensaje)
    if request.POST.get("volver") == "lista":
        return redirect("tienda:mis_deseos")
    return _volver(request, reverse("tienda:detalle_carta", args=[carta.pk]))


# --- Producto sellado ---


def catalogo_sellado(request):
    productos = productos_disponibles().select_related("categoria", "expansion")

    productos = buscar(productos, request.GET.get("q", "")[:100], "nombre", "categoria__nombre", "expansion__codigo")
    productos = filtrar_ids(productos, request, "categoria", "expansion")
    productos = productos.order_by(*ORDEN_SELLADO.get(request.GET.get("orden"), ORDEN_SELLADO["nuevas"]))

    contexto = {
        "pagina": paginar(request, productos, por_defecto=POR_PAGINA, opciones=OPCIONES_GRILLA),
        "categorias": categorias_de_tienda().filter(activo=True),
        "expansiones": Expansion.objects.filter(q_expansion_vendible()),
        "opciones_orden": OPCIONES_ORDEN,
        "seccion_tienda": "sellado",
    }
    return render(request, "tienda/catalogo_sellado.html", contexto)


def detalle_producto(request, pk):
    # productos_de_tienda: los productos de inscripción a torneos no tienen ficha pública
    producto = get_object_or_404(
        productos_de_tienda().select_related("categoria", "expansion"), pk=pk, activo=True, categoria__activo=True
    )
    return render(request, "tienda/detalle_producto.html", {"producto": producto, "seccion_tienda": "sellado"})


# --- Carrito (requiere cuenta; se guarda en la base de datos) ---


@login_required
def ver_carrito(request):
    return render(request, "tienda/carrito.html", carrito.resumen(request.user))


def _agregar(request, item, volver_a):
    """Agrega al carrito y responde según cómo se presionó el botón:
    - sin recargar (catálogo): JSON con el mensaje y las unidades del carrito (para el contador de arriba);
    - «Comprar ahora»: lleva directo al carrito para pagar;
    - normal: vuelve a la página de donde vino, con el mensaje.
    """
    form = AgregarForm(request.POST)
    ok = False
    if not form.is_valid():
        mensaje = "Indica una cantidad válida (entre 1 y 99)."
    else:
        try:
            carrito.agregar(request.user, item, form.cleaned_data["cantidad"])
        except carrito.CarritoError as error:
            mensaje = str(error)
        else:
            ok = True
            mensaje = f"Agregado al carrito: {describir(item)}."
    if _es_ajax(request):
        return JsonResponse({"ok": ok, "mensaje": mensaje, "cantidad_carrito": carrito.cantidad_de_unidades(request.user)})
    (messages.success if ok else messages.error)(request, mensaje)
    if ok and request.POST.get("comprar_ahora"):
        return redirect("tienda:carrito")
    return _volver(request, volver_a)


def _no_disponible(request, mensaje, volver_a):
    if _es_ajax(request):
        return JsonResponse({"ok": False, "mensaje": mensaje, "cantidad_carrito": carrito.cantidad_de_unidades(request.user)})
    messages.error(request, mensaje)
    return redirect(volver_a)


@login_required
@require_POST
def agregar_carta(request, pk):
    stock_carta = carrito.cartas_vendibles().filter(pk=pk).first()
    if stock_carta is None:
        # Se dio de baja o se pausó la venta mientras el cliente miraba la página
        carta_id = StockCarta.objects.filter(pk=pk, carta__activo=True).values_list("carta_id", flat=True).first()
        volver_a = reverse("tienda:detalle_carta", args=[carta_id]) if carta_id else reverse("tienda:catalogo_cartas")
        return _no_disponible(request, "Esta carta ya no está a la venta.", volver_a)
    return _agregar(request, stock_carta, reverse("tienda:detalle_carta", args=[stock_carta.carta_id]))


@login_required
@require_POST
def agregar_producto(request, pk):
    producto = carrito.productos_vendibles().filter(pk=pk).first()
    if producto is None:
        return _no_disponible(request, "Este producto ya no está a la venta.", reverse("tienda:catalogo_sellado"))
    return _agregar(request, producto, reverse("tienda:detalle_producto", args=[producto.pk]))


@login_required
@require_POST
def cambiar_cantidad(request, pk):
    # Filtrado por dueño: cada cliente solo toca su propio carrito
    linea = ItemCarrito.objects.filter(pk=pk, cliente=request.user).first()
    if linea is None:
        messages.info(request, "Ese producto ya no estaba en tu carrito.")
        return redirect("tienda:carrito")
    form = CambiarCantidadForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Indica una cantidad válida (entre 0 y 99).")
        return redirect("tienda:carrito")
    try:
        carrito.cambiar_cantidad(linea, form.cleaned_data["cantidad"])
    except carrito.CarritoError as error:
        messages.error(request, str(error))
    return redirect("tienda:carrito")


@login_required
@require_POST
def quitar_del_carrito(request, pk):
    # filter().delete(): si el botón se presiona dos veces, la segunda no hace nada
    ItemCarrito.objects.filter(pk=pk, cliente=request.user).delete()
    return redirect("tienda:carrito")


@login_required
@require_POST
def vaciar_carrito(request):
    carrito.vaciar(request.user)
    return redirect("tienda:carrito")


# --- Pago con Webpay (T3) ---


def _ir_a_webpay(request, venta, origen, url_volver):
    """Crea la transacción y muestra el formulario que lleva al cliente a Webpay."""
    url_retorno = request.build_absolute_uri(reverse("tienda:retorno_webpay"))
    try:
        url, token = webpay.iniciar_pago(venta, origen, url_retorno)
    except webpay.WebpayError as error:
        messages.error(request, str(error))
        return redirect(url_volver)
    return render(request, "tienda/ir_a_webpay.html", {"url": url, "token": token, "venta": venta})


@login_required
@correo_verificado
@require_POST
def pagar(request):
    webpay.anular_abandonados(request.user)
    datos = carrito.resumen(request.user)
    if not datos["lineas"]:
        messages.error(request, "Tu carrito está vacío.")
        return redirect("tienda:carrito")
    if datos["falta_stock"]:
        messages.error(request, "Ajusta las cantidades sin stock antes de pagar.")
        return redirect("tienda:carrito")
    try:
        venta = crear_venta_pendiente(carrito.lineas_para_venta(request.user), request.user)
    except StockInsuficiente as error:
        messages.error(request, str(error))
        return redirect("tienda:carrito")
    return _ir_a_webpay(request, venta, PagoWebpay.Origen.CARRITO, reverse("tienda:carrito"))


@login_required
@correo_verificado
@require_POST
def inscribirse_torneo(request, pk):
    torneo = get_object_or_404(Torneo, pk=pk)
    url_torneo = reverse("torneos:detalle_torneo", args=[torneo.pk])
    webpay.anular_abandonados(request.user)
    try:
        inscripcion = inscribir_web(torneo, request.user)
    except TorneoError as error:
        messages.error(request, str(error))
        return redirect(url_torneo)
    return _ir_a_webpay(request, inscripcion.venta, PagoWebpay.Origen.INSCRIPCION, url_torneo)


# Transbank devuelve al cliente con un formulario desde su propio sitio, que no trae nuestro token CSRF.
# Es seguro porque el resultado no se toma de lo que llega aquí: se le pregunta a Transbank (commit).
@csrf_exempt
@require_http_methods(["GET", "POST"])
def retorno_webpay(request):
    datos = request.POST if request.method == "POST" else request.GET
    token = datos.get("token_ws")
    token_cancelado = datos.get("TBK_TOKEN")
    orden_compra = datos.get("TBK_ORDEN_COMPRA")

    if token and not token_cancelado:
        pago = webpay.confirmar(token)
    elif token_cancelado or orden_compra:
        pago = webpay.anular(token=token_cancelado, orden_compra=orden_compra)
    else:
        pago = None
    if pago is None:
        # Llegó sin datos del pago o con un pago que no existe (botón «Atrás», recargar, dirección escrita a mano).
        # No es un error del cliente: se le muestra dónde revisar sus compras.
        if request.user.is_authenticated:
            messages.info(request, "No encontramos un pago en curso. Aquí puedes revisar el estado de tus compras.")
            return redirect("ventas:mis_compras")
        messages.info(request, "No encontramos un pago en curso. Inicia sesión para revisar tus compras.")
        return redirect("inicio")
    return redirect("tienda:resultado_pago", pago.pk)


@login_required
def resultado_pago(request, pk):
    # Filtrado por dueño: cada cliente solo ve sus propios pagos
    pago = PagoWebpay.objects.select_related("venta").filter(pk=pk, venta__cliente=request.user).first()
    if pago is None:
        messages.warning(request, "No encontramos ese pago entre los tuyos.")
        return redirect("ventas:mis_compras")
    inscripcion = Inscripcion.objects.select_related("torneo").filter(venta=pago.venta).first()
    return render(request, "tienda/resultado_pago.html", {"pago": pago, "venta": pago.venta, "inscripcion": inscripcion})
