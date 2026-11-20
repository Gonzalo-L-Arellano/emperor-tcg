from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from inventario.models import Carta, Expansion, categorias_de_tienda, productos_de_tienda
from ventas.servicios import describir

from . import carrito
from .consultas import cartas_disponibles, estados_con_stock, productos_disponibles
from .forms import AgregarForm, CambiarCantidadForm
from .models import ItemCarrito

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
    cartas = cartas_disponibles().select_related("expansion")

    busqueda = request.GET.get("q", "").strip()
    if busqueda:
        cartas = cartas.filter(Q(nombre__icontains=busqueda) | Q(codigo__icontains=busqueda))
    for campo in ("expansion", "rareza", "tipo", "color"):
        valor = request.GET.get(campo)
        if valor:
            cartas = cartas.filter(**{campo: valor})
    cartas = cartas.order_by(*ORDEN_CARTAS.get(request.GET.get("orden"), ORDEN_CARTAS["nuevas"]))

    contexto = {
        "pagina": Paginator(cartas, POR_PAGINA).get_page(request.GET.get("pagina")),
        "expansiones": Expansion.objects.all(),
        "rarezas": Carta.Rareza.choices,
        "tipos": Carta.Tipo.choices,
        "colores": Carta.Color.choices,
        "opciones_orden": OPCIONES_ORDEN,
        "seccion_tienda": "cartas",
    }
    return render(request, "tienda/catalogo_cartas.html", contexto)


def detalle_carta(request, pk):
    carta = get_object_or_404(Carta.objects.select_related("expansion"), pk=pk, activo=True)
    contexto = {"carta": carta, "estados": estados_con_stock(carta), "seccion_tienda": "cartas"}
    return render(request, "tienda/detalle_carta.html", contexto)


# --- Producto sellado ---


def catalogo_sellado(request):
    productos = productos_disponibles().select_related("categoria", "expansion")

    busqueda = request.GET.get("q", "").strip()
    if busqueda:
        productos = productos.filter(nombre__icontains=busqueda)
    for campo in ("categoria", "expansion"):
        valor = request.GET.get(campo)
        if valor:
            productos = productos.filter(**{campo: valor})
    productos = productos.order_by(*ORDEN_SELLADO.get(request.GET.get("orden"), ORDEN_SELLADO["nuevas"]))

    contexto = {
        "pagina": Paginator(productos, POR_PAGINA).get_page(request.GET.get("pagina")),
        "categorias": categorias_de_tienda().filter(activo=True),
        "expansiones": Expansion.objects.all(),
        "opciones_orden": OPCIONES_ORDEN,
        "seccion_tienda": "sellado",
    }
    return render(request, "tienda/catalogo_sellado.html", contexto)


def detalle_producto(request, pk):
    # productos_de_tienda: los productos de inscripción a torneos no tienen ficha pública
    producto = get_object_or_404(
        productos_de_tienda().select_related("categoria", "expansion"), pk=pk, activo=True
    )
    return render(request, "tienda/detalle_producto.html", {"producto": producto, "seccion_tienda": "sellado"})


# --- Carrito (requiere cuenta; se guarda en la base de datos) ---


@login_required
def ver_carrito(request):
    return render(request, "tienda/carrito.html", carrito.resumen(request.user))


def _agregar(request, item):
    form = AgregarForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Indica una cantidad válida (entre 1 y 99).")
        return
    try:
        carrito.agregar(request.user, item, form.cleaned_data["cantidad"])
    except carrito.CarritoError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, f"Agregado al carrito: {describir(item)}.")


@login_required
@require_POST
def agregar_carta(request, pk):
    stock_carta = get_object_or_404(carrito.cartas_vendibles(), pk=pk)
    _agregar(request, stock_carta)
    return redirect("tienda:detalle_carta", stock_carta.carta_id)


@login_required
@require_POST
def agregar_producto(request, pk):
    producto = get_object_or_404(carrito.productos_vendibles(), pk=pk)
    _agregar(request, producto)
    return redirect("tienda:detalle_producto", producto.pk)


@login_required
@require_POST
def cambiar_cantidad(request, pk):
    # Filtrado por dueño: cada cliente solo toca su propio carrito
    linea = get_object_or_404(ItemCarrito, pk=pk, cliente=request.user)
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
    linea = get_object_or_404(ItemCarrito, pk=pk, cliente=request.user)
    linea.delete()
    return redirect("tienda:carrito")


@login_required
@require_POST
def vaciar_carrito(request):
    carrito.vaciar(request.user)
    return redirect("tienda:carrito")
