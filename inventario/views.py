from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import F, Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from cuentas.permisos import solo_administrador, solo_personal

from .forms import CartaForm, MovimientoForm, PrecioForm, ProductoCrearForm, ProductoForm, StockCartaForm
from .models import Carta, Categoria, Expansion, MovimientoStock, Producto, StockCarta
from .stock import StockInsuficiente, ajustar_stock, cambiar_precio, registrar_movimiento

POR_PAGINA = 50


# --- Productos sellados ---


@solo_personal
def lista_productos(request):
    productos = Producto.objects.filter(activo=True).select_related("categoria", "expansion")

    busqueda = request.GET.get("busqueda", "").strip()
    categoria = request.GET.get("categoria")
    expansion = request.GET.get("expansion")
    alerta = request.GET.get("alerta")

    if busqueda:
        productos = productos.filter(Q(nombre__icontains=busqueda) | Q(sku__icontains=busqueda))
    if categoria:
        productos = productos.filter(categoria_id=categoria)
    if expansion:
        productos = productos.filter(expansion_id=expansion)
    if alerta == "bajo":
        productos = productos.filter(stock__lte=F("stock_minimo"))
    elif alerta == "critico":
        productos = productos.filter(stock__lte=F("stock_critico"))

    contexto = {
        "pagina": Paginator(productos, POR_PAGINA).get_page(request.GET.get("pagina")),
        "categorias": Categoria.objects.filter(activo=True),
        "expansiones": Expansion.objects.all(),
        "total_bajo": Producto.objects.filter(activo=True, stock__lte=F("stock_minimo")).count(),
        "total_critico": Producto.objects.filter(activo=True, stock__lte=F("stock_critico")).count(),
    }
    return render(request, "inventario/lista_productos.html", contexto)


@solo_personal
def crear_producto(request):
    if request.method == "POST":
        form = ProductoCrearForm(request.POST, request.FILES)
        if form.is_valid():
            with transaction.atomic():
                producto = form.save()
                stock_inicial = form.cleaned_data["stock_inicial"]
                if stock_inicial > 0:
                    registrar_movimiento(
                        producto, MovimientoStock.Tipo.ENTRADA, stock_inicial, request.user, "Stock inicial"
                    )
            messages.success(request, f"Producto {producto.sku} creado.")
            return redirect("inventario:lista_productos")
    else:
        form = ProductoCrearForm()

    return render(request, "inventario/producto_form.html", {"form": form, "titulo": "Nuevo producto"})


@solo_administrador
def editar_producto(request, pk):
    producto = get_object_or_404(Producto, pk=pk)

    if request.method == "POST":
        form = ProductoForm(request.POST, request.FILES, instance=producto)
        if form.is_valid():
            form.save()
            messages.success(request, f"Producto {producto.sku} actualizado.")
            return redirect("inventario:lista_productos")
    else:
        form = ProductoForm(instance=producto)

    titulo = f"Editar {producto.sku}"
    return render(request, "inventario/producto_form.html", {"form": form, "titulo": titulo})


@solo_administrador
@require_POST
def cambiar_estado_producto(request, pk):
    """Baja lógica (o reactivación). No se borra para conservar ventas y movimientos."""
    producto = get_object_or_404(Producto, pk=pk)
    producto.activo = not producto.activo
    producto.save(update_fields=["activo"])
    estado = "reactivado" if producto.activo else "dado de baja"
    messages.success(request, f"Producto {producto.sku} {estado}.")
    return redirect("inventario:lista_productos")


@solo_personal
def movimiento_producto(request, pk):
    producto = get_object_or_404(Producto, pk=pk, activo=True)
    return _vista_movimiento(request, producto, producto.movimientos.all(), str(producto))


# --- Cartas sueltas ---


@solo_personal
def lista_cartas(request):
    cartas = (
        Carta.objects.filter(activo=True)
        .select_related("expansion")
        .annotate(stock_total=Sum("stocks__stock"))
        .order_by("codigo", "variante")  # con Sum, Django ignora el orden por defecto del modelo
    )

    busqueda = request.GET.get("busqueda", "").strip()
    if busqueda:
        cartas = cartas.filter(Q(nombre__icontains=busqueda) | Q(codigo__icontains=busqueda))
    for campo in ("expansion", "rareza", "tipo", "color"):
        valor = request.GET.get(campo)
        if valor:
            cartas = cartas.filter(**{campo: valor})

    contexto = {
        "pagina": Paginator(cartas, POR_PAGINA).get_page(request.GET.get("pagina")),
        "expansiones": Expansion.objects.all(),
        "rarezas": Carta.Rareza.choices,
        "tipos": Carta.Tipo.choices,
        "colores": Carta.Color.choices,
    }
    return render(request, "inventario/lista_cartas.html", contexto)


@solo_personal
def crear_carta(request):
    if request.method == "POST":
        form = CartaForm(request.POST, request.FILES)
        if form.is_valid():
            carta = form.save()
            messages.success(request, f"Carta {carta} creada. Agrega sus estados y precios.")
            return redirect("inventario:detalle_carta", pk=carta.pk)
    else:
        form = CartaForm()

    return render(request, "inventario/carta_form.html", {"form": form, "titulo": "Nueva carta"})


@solo_administrador
def editar_carta(request, pk):
    carta = get_object_or_404(Carta, pk=pk)

    if request.method == "POST":
        form = CartaForm(request.POST, request.FILES, instance=carta)
        if form.is_valid():
            form.save()
            messages.success(request, "Carta actualizada.")
            return redirect("inventario:detalle_carta", pk=carta.pk)
    else:
        form = CartaForm(instance=carta)

    return render(request, "inventario/carta_form.html", {"form": form, "titulo": f"Editar {carta}"})


@solo_personal
def detalle_carta(request, pk, form_stock=None):
    carta = get_object_or_404(Carta.objects.select_related("expansion"), pk=pk)
    contexto = {
        "carta": carta,
        "stocks": carta.stocks.all(),
        "form_stock": form_stock or StockCartaForm(carta=carta),
    }
    return render(request, "inventario/detalle_carta.html", contexto)


@solo_personal
@require_POST
def agregar_stock_carta(request, pk):
    """Agrega un estado/idioma a la carta con su precio y stock inicial."""
    carta = get_object_or_404(Carta, pk=pk)
    form = StockCartaForm(request.POST, carta=carta)
    if not form.is_valid():
        return detalle_carta(request, pk, form_stock=form)

    datos = form.cleaned_data
    with transaction.atomic():
        stock_carta = StockCarta.objects.create(
            carta=carta, estado=datos["estado"], idioma=datos["idioma"], precio=datos["precio"]
        )
        if datos["stock_inicial"] > 0:
            registrar_movimiento(
                stock_carta, MovimientoStock.Tipo.ENTRADA, datos["stock_inicial"], request.user, "Stock inicial"
            )
    messages.success(request, f"Agregado {stock_carta.get_estado_display()} ({stock_carta.get_idioma_display()}).")
    return redirect("inventario:detalle_carta", pk=carta.pk)


@solo_administrador
@require_POST
def cambiar_precio_carta(request, pk):
    stock_carta = get_object_or_404(StockCarta, pk=pk)
    form = PrecioForm(request.POST)
    if form.is_valid():
        if cambiar_precio(stock_carta, form.cleaned_data["precio"], request.user):
            messages.success(request, f"Precio de {stock_carta} actualizado a ${stock_carta.precio}.")
    else:
        messages.error(request, "El precio debe ser un número mayor a 0.")
    return redirect("inventario:detalle_carta", pk=stock_carta.carta_id)


@solo_personal
def movimiento_carta(request, pk):
    stock_carta = get_object_or_404(StockCarta.objects.select_related("carta"), pk=pk)
    return _vista_movimiento(request, stock_carta, stock_carta.movimientos.all(), str(stock_carta))


# --- Movimientos ---


def _vista_movimiento(request, item, movimientos, nombre):
    """Formulario de entrada/salida/ajuste, compartido por productos y cartas."""
    permitir_ajuste = request.user.es_administrador

    if request.method == "POST":
        form = MovimientoForm(request.POST, permitir_ajuste=permitir_ajuste)
        if form.is_valid():
            tipo = form.cleaned_data["tipo"]
            cantidad = form.cleaned_data["cantidad"]
            motivo = form.cleaned_data["motivo"]
            try:
                if tipo == MovimientoStock.Tipo.AJUSTE:
                    ajustar_stock(item, cantidad, request.user, motivo)
                else:
                    registrar_movimiento(item, tipo, cantidad, request.user, motivo)
            except StockInsuficiente as error:
                form.add_error("cantidad", str(error))
            else:
                messages.success(request, f"Stock actualizado. Stock actual: {item.stock}.")
                return redirect(request.path)
    else:
        form = MovimientoForm(permitir_ajuste=permitir_ajuste)

    contexto = {"item": item, "nombre": nombre, "form": form, "movimientos": movimientos[:20]}
    return render(request, "inventario/movimiento.html", contexto)


@solo_administrador
def lista_movimientos(request):
    movimientos = MovimientoStock.objects.select_related("producto", "stock_carta__carta", "usuario")
    tipo = request.GET.get("tipo")
    if tipo:
        movimientos = movimientos.filter(tipo=tipo)

    contexto = {
        "pagina": Paginator(movimientos, POR_PAGINA).get_page(request.GET.get("pagina")),
        "tipos": MovimientoStock.Tipo.choices,
    }
    return render(request, "inventario/lista_movimientos.html", contexto)
