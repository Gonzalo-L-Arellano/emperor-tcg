from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, F, Q, Sum
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from config.busqueda import buscar
from config.excel import Hoja, describir_filtros, respuesta_excel
from config.paginacion import paginar
from config.filtros import estado_pedido, fecha_valida, filtrar_ids, id_valido
from config.validadores import normalizar_rut
from cuentas.models import Usuario
from cuentas.permisos import administrador_o_permiso, solo_administrador, solo_personal

from . import qr
from . import precios
from .forms import (
    MAX_ARCHIVOS_SUBIDA, AperturaForm, CartaCrearForm, CartaForm, CartasAperturaFormSet, CategoriaForm, ExpansionForm,
    ImagenesCartasForm, ImportarForm,
    LineasRecepcionFormSet, MovimientoForm, PrecioForm, ProductoCrearForm, ProductoForm, ProveedorForm,
    RecepcionForm, StockCartaForm, ultimos_costos,
)
from .imagenes_cartas import ErrorImagenes, asignar_imagenes
from .importacion import (
    ErrorImportacion, aplicar_cartas, aplicar_productos, leer_cartas, leer_productos, plantilla_cartas,
    plantilla_productos, revisar_cartas, revisar_productos, vista_previa_cartas, vista_previa_productos,
)
from .models import (
    Apertura, Carta, Expansion, HistorialPrecio, MovimientoStock, Producto, Proveedor, Recepcion, StockCarta, categorias_de_tienda,
    productos_de_tienda, productos_vendibles, q_expansion_vendible,
)
from .recepciones import RecepcionError, registrar_recepcion
from .stock import StockInsuficiente, ajustar_stock, cambiar_precio, registrar_movimiento

POR_PAGINA = 50
MAX_ETIQUETAS = 500
MAX_ERRORES_VISIBLES = 50
puede_imprimir_qr = administrador_o_permiso("inventario.imprimir_qr")


def _puede_qr(usuario):
    return usuario.es_administrador or usuario.has_perm("inventario.imprimir_qr")


# --- Productos sellados ---


def _productos_filtrados(request):
    """Productos según los filtros de la lista (los usa también la exportación a Excel).

    Por defecto, solo los activos. El administrador puede ver los dados de baja (`?estado=baja`) para reactivarlos.
    """
    dados_de_baja = request.GET.get("estado") == "baja" and request.user.es_administrador
    productos = productos_de_tienda().filter(activo=not dados_de_baja).select_related("categoria", "expansion")

    busqueda = request.GET.get("busqueda", "").strip()
    alerta = request.GET.get("alerta")

    productos = buscar(productos, busqueda, "nombre", "sku", "codigo_barras")
    productos = filtrar_ids(productos, request, "categoria", "expansion")
    if alerta == "bajo":
        productos = productos.filter(stock__lte=F("stock_minimo"))
    elif alerta == "critico":
        productos = productos.filter(stock__lte=F("stock_critico"))
    venta = request.GET.get("venta")
    vendibles = productos_vendibles().values("pk")
    if venta == "en_venta":
        productos = productos.filter(pk__in=vendibles)
    elif venta == "bloqueado":
        productos = productos.exclude(pk__in=vendibles)
    return productos


@solo_personal
def lista_productos(request):
    productos = _productos_filtrados(request)
    activos = productos_de_tienda().filter(activo=True)
    resumen = activos.aggregate(productos=Count("pk"), unidades=Sum("stock"))
    contexto = {
        "pagina": paginar(request, productos),
        "categorias": categorias_de_tienda().order_by("-activo", "nombre"),
        "expansiones": Expansion.objects.all(),
        # Resumen de todo el producto activo (no depende de los filtros)
        "total_productos": resumen["productos"],
        "total_unidades": resumen["unidades"] or 0,
        "total_bajo": activos.filter(stock__lte=F("stock_minimo")).count(),
        "total_critico": activos.filter(stock__lte=F("stock_critico")).count(),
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
    producto.activo = estado_pedido(request, producto.activo)
    producto.save(update_fields=["activo"])
    if producto.activo:
        messages.success(request, f"Producto {producto.sku} reactivado: vuelve al inventario y a la venta.")
    else:
        messages.success(request, f"Producto {producto.sku} dado de baja. Puedes reactivarlo desde «Dados de baja».")
    return redirect("inventario:lista_productos")


@solo_personal
def movimiento_producto(request, pk):
    producto = get_object_or_404(Producto, pk=pk, activo=True)
    return _vista_movimiento(request, producto, producto.movimientos.all(), str(producto))


# --- Cartas sueltas ---


def _cartas_filtradas(request):
    """Cartas según los filtros de la lista (los usa también la exportación a Excel).

    Por defecto, solo las activas. El administrador puede ver las dadas de baja (`?estado=baja`) para reactivarlas.
    """
    dadas_de_baja = request.GET.get("estado") == "baja" and request.user.es_administrador
    # La búsqueda va antes de sumar el stock (sin tildes ni mayúsculas: config/busqueda.py)
    cartas = buscar(Carta.objects.filter(activo=not dadas_de_baja), request.GET.get("busqueda", ""), "codigo", "nombre")
    cartas = (
        cartas.select_related("expansion")
        .annotate(stock_total=Sum("stocks__stock"))
        .order_by("codigo", "variante")  # con Sum, Django ignora el orden por defecto del modelo
    )
    cartas = filtrar_ids(cartas, request, "expansion")
    for campo in ("rareza", "tipo", "color"):
        valor = request.GET.get(campo)
        if valor:
            cartas = cartas.filter(**{campo: valor})
    venta = request.GET.get("venta")
    if venta == "pausada":
        cartas = cartas.filter(en_venta=False)
    elif venta == "en_venta":
        cartas = cartas.filter(en_venta=True).filter(q_expansion_vendible("expansion__"))
    elif venta == "bloqueada":
        cartas = cartas.exclude(q_expansion_vendible("expansion__"))
    stock = request.GET.get("stock")
    if stock == "con":
        cartas = cartas.filter(stock_total__gt=0)
    elif stock == "sin":
        cartas = cartas.filter(Q(stock_total=0) | Q(stock_total__isnull=True))
    return cartas


@solo_personal
def lista_cartas(request):
    cartas = _cartas_filtradas(request)

    # Resumen de todas las cartas activas (no depende de los filtros)
    total_cartas = Carta.objects.filter(activo=True).count()
    con_stock = Carta.objects.filter(activo=True, stocks__stock__gt=0).distinct().count()
    unidades = StockCarta.objects.filter(carta__activo=True).aggregate(total=Sum("stock"))["total"]

    contexto = {
        "pagina": paginar(request, cartas),
        "total_cartas": total_cartas,
        "total_con_stock": con_stock,
        "total_sin_stock": total_cartas - con_stock,
        "total_unidades": unidades or 0,
        "total_pausadas": Carta.objects.filter(activo=True, en_venta=False).count(),
        "total_de_baja": Carta.objects.filter(activo=False).count(),
        "expansiones": Expansion.objects.all(),
        "rarezas": Carta.Rareza.choices,
        "tipos": Carta.Tipo.choices,
        "colores": Carta.Color.choices,
        "puede_qr": _puede_qr(request.user),
    }
    return render(request, "inventario/lista_cartas.html", contexto)


@solo_administrador
def exportar_cartas(request):
    """Cartas filtradas en Excel: una fila por estado, con su precio, stock y valor."""
    stocks = (
        StockCarta.objects.filter(carta__in=_cartas_filtradas(request))
        .select_related("carta__expansion")
        .order_by("carta__codigo", "carta__variante", "estado")
    )
    filas = [
        [s.carta.codigo, s.carta.nombre, s.carta.get_variante_display(), s.carta.expansion.codigo,
         s.carta.get_rareza_display(), s.carta.get_tipo_display(), s.carta.get_color_display() if s.carta.color else "",
         s.get_estado_display(), s.precio, s.stock, s.precio * s.stock,
         "Sí" if s.carta.vendible else ("Pausada" if s.carta.activo else "De baja"),
         s.costo_promedio or "", s.costo_promedio * s.stock]
        for s in stocks
    ]
    return respuesta_excel("cartas", [Hoja(
        "Cartas", ["Código", "Nombre", "Variante", "Expansión", "Rareza", "Tipo", "Color", "Estado",
                   "Precio de venta", "Stock", "Valor a precio de venta", "A la venta", "Costo promedio",
                   "Valor a costo"],
        filas, pesos=["Precio de venta", "Valor a precio de venta", "Costo promedio", "Valor a costo"],
        totales=["Stock", "Valor a precio de venta", "Valor a costo"],
        titulo_largo="Inventario de cartas sueltas (una fila por estado)", filtros=describir_filtros(request),
    )])


@solo_administrador
def exportar_productos(request):
    productos = _productos_filtrados(request).order_by("sku")
    filas = [
        [p.sku, p.nombre, p.categoria.nombre, p.expansion.codigo if p.expansion else "", p.precio, p.stock,
         p.stock_minimo, p.stock_critico, p.precio * p.stock, p.costo_promedio or "", p.costo_promedio * p.stock,
         "Activo" if p.activo else "De baja"]
        for p in productos
    ]
    return respuesta_excel("productos", [Hoja(
        "Productos", ["SKU", "Nombre", "Categoría", "Expansión", "Precio de venta", "Stock", "Stock mínimo",
                      "Stock crítico", "Valor a precio de venta", "Costo promedio", "Valor a costo", "Estado"],
        filas, pesos=["Precio de venta", "Valor a precio de venta", "Costo promedio", "Valor a costo"],
        totales=["Stock", "Valor a precio de venta", "Valor a costo"],
        titulo_largo="Inventario de producto sellado", filtros=describir_filtros(request),
    )])


@solo_personal
def crear_carta(request):
    """Carta y sus estados (precio y stock inicial) en un solo formulario."""
    if request.method == "POST":
        form = CartaCrearForm(request.POST, request.FILES)
        if form.is_valid():
            with transaction.atomic():
                carta = form.save()
                for estado, precio, stock_inicial in form.estados():
                    stock_carta = StockCarta.objects.create(carta=carta, estado=estado, precio=precio)
                    if stock_inicial:
                        registrar_movimiento(
                            stock_carta, MovimientoStock.Tipo.ENTRADA, stock_inicial, request.user, "Stock inicial"
                        )
            cantidad = len(form.estados())
            if cantidad:
                messages.success(request, f"Carta {carta} creada con {cantidad} estado{'s' if cantidad > 1 else ''}.")
            else:
                messages.success(request, f"Carta {carta} creada. Agrega sus estados con precio y stock cuando la tengas.")
            return redirect("inventario:detalle_carta", pk=carta.pk)
    else:
        form = CartaCrearForm()

    return render(request, "inventario/carta_form.html", {"form": form, "titulo": "Nueva carta", "nueva": True})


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
    """Ficha de la carta: estados con precio, stock y costo, agregar estado, y el historial de precios."""
    carta = get_object_or_404(Carta.objects.select_related("expansion", "pausada_por"), pk=pk)
    stocks = list(carta.stocks.all())
    for stock_carta in stocks:
        if stock_carta.costo_promedio:
            stock_carta.margen = precios.margen_bruto(stock_carta.precio, stock_carta.costo_promedio)
    form_stock = form_stock or StockCartaForm(carta=carta)
    contexto = {
        "carta": carta,
        "stocks": stocks,
        "total_stock": sum(stock_carta.stock for stock_carta in stocks),
        "form_stock": form_stock,
        "faltan_estados": len(form_stock.fields["estado"].choices) > 0,
        "puede_qr": _puede_qr(request.user),
        "datos_grafico": precios.datos_grafico(carta, con_costo=request.user.es_administrador),
        "cambios": precios.ultimos_cambios(carta),
    }
    return render(request, "inventario/detalle_carta.html", contexto)


def _cambios_filtrados(request, carta=None):
    """Cambios de precio según los filtros del historial (los usa también la exportación a Excel).

    Con `carta`, solo los de esa carta (historial individual); si no, de todas, con búsqueda por carta.
    """
    cambios = HistorialPrecio.objects.select_related("stock_carta__carta__expansion", "usuario")
    if carta is not None:
        cambios = cambios.filter(stock_carta__carta=carta)
    else:
        cambios = buscar(cambios, request.GET.get("busqueda", ""), "stock_carta__carta__codigo", "stock_carta__carta__nombre")
        carta_id = id_valido(request.GET.get("carta"))
        if carta_id:
            cambios = cambios.filter(stock_carta__carta_id=carta_id)
    estado = request.GET.get("estado")
    if estado in StockCarta.Estado.values:
        cambios = cambios.filter(stock_carta__estado=estado)
    direccion = request.GET.get("direccion")
    if direccion == "sube":
        cambios = cambios.filter(precio_nuevo__gt=F("precio_anterior"))
    elif direccion == "baja":
        cambios = cambios.filter(precio_nuevo__lt=F("precio_anterior"))
    cambios = filtrar_ids(cambios, request, "usuario")
    desde = fecha_valida(request.GET.get("desde"))
    hasta = fecha_valida(request.GET.get("hasta"))
    if desde:
        cambios = cambios.filter(fecha__date__gte=desde)
    if hasta:
        cambios = cambios.filter(fecha__date__lte=hasta)
    return cambios


@solo_administrador
def historial_precios(request):
    """Todos los cambios de precio de las cartas (quién, cuándo, de cuánto a cuánto), con filtros y Excel."""
    cambios = _cambios_filtrados(request)
    if "exportar" in request.GET:
        filas = [
            [c.fecha, c.stock_carta.carta.codigo, c.stock_carta.carta.nombre, c.stock_carta.carta.get_variante_display(),
             c.stock_carta.get_estado_display(), c.precio_anterior, c.precio_nuevo, c.precio_nuevo - c.precio_anterior,
             (precios.variacion(c.precio_anterior, c.precio_nuevo) or 0) / 100,
             c.usuario.get_full_name() or c.usuario.username if c.usuario else ""]
            for c in cambios.order_by("fecha")
        ]
        return respuesta_excel("historial_de_precios", [Hoja(
            "Cambios de precio", ["Fecha", "Código", "Carta", "Variante", "Estado", "Precio anterior", "Precio nuevo",
                                  "Diferencia", "Variación", "Cambiado por"],
            filas, pesos=["Precio anterior", "Precio nuevo", "Diferencia"], porcentajes=["Variación"],
            titulo_largo="Historial de precios de cartas", filtros=describir_filtros(request),
        )])
    pagina = paginar(request, cambios)
    for cambio in pagina:
        cambio.variacion = precios.variacion(cambio.precio_anterior, cambio.precio_nuevo)
    contexto = {
        "pagina": pagina,
        "estados": StockCarta.Estado.choices,
        "usuarios": Usuario.objects.filter(rol__in=[Usuario.Rol.ADMINISTRADOR, Usuario.Rol.VENDEDOR]).order_by("username"),
        "carta_filtrada": Carta.objects.filter(pk=id_valido(request.GET.get("carta"))).first(),
    }
    return render(request, "inventario/historial_precios.html", contexto)


@solo_administrador
def historial_precios_carta(request, pk):
    """Historial de precios de UNA carta: resumen por estado, gráfico y todos sus cambios, con filtros y Excel."""
    carta = get_object_or_404(Carta.objects.select_related("expansion"), pk=pk)
    cambios = _cambios_filtrados(request, carta=carta)
    if "exportar" in request.GET:
        filas = [
            [c.fecha, c.stock_carta.get_estado_display(), c.precio_anterior, c.precio_nuevo,
             c.precio_nuevo - c.precio_anterior, (precios.variacion(c.precio_anterior, c.precio_nuevo) or 0) / 100,
             c.usuario.get_full_name() or c.usuario.username if c.usuario else ""]
            for c in cambios.order_by("fecha")
        ]
        return respuesta_excel(f"historial_de_precios_{carta.codigo}", [Hoja(
            "Cambios de precio", ["Fecha", "Estado", "Precio anterior", "Precio nuevo", "Diferencia", "Variación",
                                  "Cambiado por"],
            filas, pesos=["Precio anterior", "Precio nuevo", "Diferencia"], porcentajes=["Variación"],
            titulo_largo=f"Historial de precios de {carta}", filtros=describir_filtros(request),
        )])
    pagina = paginar(request, cambios)
    for cambio in pagina:
        cambio.variacion = precios.variacion(cambio.precio_anterior, cambio.precio_nuevo)
        cambio.diferencia = cambio.precio_nuevo - cambio.precio_anterior
        cambio.diferencia_abs = abs(cambio.diferencia)
    contexto = {
        "carta": carta,
        "resumen": precios.resumen_por_estado(carta),
        "datos_grafico": precios.datos_grafico(carta, con_costo=True),
        "pagina": pagina,
        "estados": [(s.estado, s.get_estado_display()) for s in carta.stocks.all()],
    }
    return render(request, "inventario/historial_precios_carta.html", contexto)


@solo_administrador
@require_POST
def pausar_venta_carta(request, pk):
    """Pausa o reanuda la venta de la carta. Sigue en el inventario y se puede publicar en «Se busca»."""
    carta = get_object_or_404(Carta, pk=pk, activo=True)
    a_la_venta = estado_pedido(request, carta.en_venta)
    if a_la_venta == carta.en_venta:
        pass  # el botón se presionó dos veces: ya quedó como se pidió
    elif not a_la_venta:
        carta.pausar_venta(request.user, request.POST.get("motivo", "").strip()[:200])
    else:
        carta.reanudar_venta()
    if carta.en_venta:
        messages.success(request, f"{carta} volvió al catálogo: se vende en la tienda y en el POS.")
    else:
        messages.success(request, f"{carta} quedó pausada en el catálogo: no aparece en la tienda ni en el POS.")
    return redirect("inventario:detalle_carta", pk=carta.pk)


@solo_administrador
@require_POST
def cambiar_estado_carta(request, pk):
    """Baja lógica de la carta (o reactivación). Dada de baja sale del inventario, la tienda, el POS,
    las etiquetas QR y «Se busca»; no se borra para conservar ventas, compras y movimientos."""
    carta = get_object_or_404(Carta, pk=pk)
    activa = estado_pedido(request, carta.activo)
    if activa != carta.activo:  # si el botón se presionó dos veces, ya quedó como se pidió
        carta.activo = activa
        carta.save(update_fields=["activo"])
    if carta.activo:
        messages.success(request, f"{carta} reactivada: vuelve al inventario{' y a la venta' if carta.vendible else ''}.")
        return redirect("inventario:detalle_carta", pk=carta.pk)
    messages.success(request, f"{carta} dada de baja. Puedes reactivarla en Cartas sueltas → «Mostrar: Dadas de baja».")
    return redirect("inventario:lista_cartas")


@solo_personal
@require_POST
def agregar_stock_carta(request, pk):
    """Agrega un estado a la carta con su precio y stock inicial."""
    carta = get_object_or_404(Carta, pk=pk, activo=True)
    form = StockCartaForm(request.POST, carta=carta)
    if not form.is_valid():
        return detalle_carta(request, pk, form_stock=form)

    datos = form.cleaned_data
    with transaction.atomic():
        stock_carta = StockCarta.objects.create(
            carta=carta, estado=datos["estado"], precio=datos["precio"]
        )
        if datos["stock_inicial"] > 0:
            registrar_movimiento(
                stock_carta, MovimientoStock.Tipo.ENTRADA, datos["stock_inicial"], request.user, "Stock inicial"
            )
    messages.success(request, f"Agregado el estado {stock_carta.get_estado_display()}.")
    return redirect("inventario:detalle_carta", pk=carta.pk)


@solo_administrador
@require_POST
def cambiar_precio_carta(request, pk):
    stock_carta = get_object_or_404(StockCarta, pk=pk, carta__activo=True)
    form = PrecioForm(request.POST)
    if form.is_valid():
        if cambiar_precio(stock_carta, form.cleaned_data["precio"], request.user):
            messages.success(request, f"Precio de {stock_carta} actualizado a ${stock_carta.precio}.")
    else:
        messages.error(request, "Precio no válido: " + " ".join(form.errors.get("precio", [])))
    return redirect("inventario:detalle_carta", pk=stock_carta.carta_id)


@solo_personal
def movimiento_carta(request, pk):
    stock_carta = get_object_or_404(StockCarta.objects.select_related("carta"), pk=pk, carta__activo=True)
    return _vista_movimiento(request, stock_carta, stock_carta.movimientos.all(), str(stock_carta))


# --- Expansiones y categorías (solo administrador; no se borran porque tienen cartas o productos) ---


@solo_administrador
def lista_expansiones(request):
    expansiones = Expansion.objects.annotate(
        total_cartas=Count("cartas", filter=Q(cartas__activo=True), distinct=True),
        total_productos=Count("productos", filter=Q(productos__activo=True), distinct=True),
    ).order_by("-activa", "-fecha_lanzamiento", "codigo")
    return render(request, "inventario/lista_expansiones.html", {"pagina": paginar(request, expansiones)})


@solo_administrador
def crear_expansion(request):
    return _guardar_formulario(
        request, ExpansionForm, None, "Nueva expansión", "inventario:lista_expansiones", "Expansión {} creada."
    )


@solo_administrador
def editar_expansion(request, pk):
    expansion = get_object_or_404(Expansion, pk=pk)
    return _guardar_formulario(
        request, ExpansionForm, expansion, f"Editar {expansion.codigo}", "inventario:lista_expansiones",
        "Expansión {} actualizada.",
    )


@solo_administrador
@require_POST
def cambiar_estado_expansion(request, pk):
    """Desactivar una expansión (por ejemplo, anulada) bloquea la venta de sus cartas y productos;
    siguen en el inventario. Al reactivarla vuelven a venderse (salvo que aún sea «Próximamente»)."""
    expansion = get_object_or_404(Expansion, pk=pk)
    expansion.activa = estado_pedido(request, expansion.activa)
    expansion.save(update_fields=["activa"])
    if expansion.activa:
        detalle = " Sus cartas y productos vuelven a la venta." if not expansion.proximamente else (
            f" Sigue como «Próximamente» hasta el {expansion.fecha_lanzamiento:%d/%m/%Y}."
        )
        messages.success(request, f"Expansión {expansion.codigo} activada.{detalle}")
    else:
        messages.success(request, f"Expansión {expansion.codigo} desactivada: sus cartas y productos no se venden.")
    return redirect("inventario:lista_expansiones")


@solo_administrador
def lista_categorias(request):
    categorias = categorias_de_tienda().annotate(
        total_productos=Count("productos", filter=Q(productos__activo=True))
    ).order_by("-activo", "nombre")
    return render(request, "inventario/lista_categorias.html", {"pagina": paginar(request, categorias)})


@solo_administrador
def crear_categoria(request):
    return _guardar_formulario(
        request, CategoriaForm, None, "Nueva categoría", "inventario:lista_categorias", "Categoría {} creada."
    )


@solo_administrador
def editar_categoria(request, pk):
    categoria = get_object_or_404(categorias_de_tienda(), pk=pk)
    return _guardar_formulario(
        request, CategoriaForm, categoria, f"Editar {categoria.nombre}", "inventario:lista_categorias",
        "Categoría {} actualizada.",
    )


@solo_administrador
@require_POST
def cambiar_estado_categoria(request, pk):
    """Una categoría desactivada deja de aparecer al crear productos y sus productos dejan de venderse
    (tienda y POS); siguen en el inventario. Al reactivarla vuelven a la venta."""
    categoria = get_object_or_404(categorias_de_tienda(), pk=pk)
    categoria.activo = estado_pedido(request, categoria.activo)
    categoria.save(update_fields=["activo"])
    if categoria.activo:
        messages.success(request, f"Categoría {categoria.nombre} activada: sus productos vuelven a la venta.")
    else:
        messages.success(request, f"Categoría {categoria.nombre} desactivada: sus productos no se venden.")
    return redirect("inventario:lista_categorias")


def _guardar_formulario(request, clase_form, instancia, titulo, url_volver, mensaje):
    """Crear o editar con un ModelForm simple y volver al listado."""
    if request.method == "POST":
        form = clase_form(request.POST, instance=instancia)
        if form.is_valid():
            objeto = form.save()
            messages.success(request, mensaje.format(objeto))
            return redirect(url_volver)
    else:
        form = clase_form(instance=instancia)
    contexto = {"form": form, "titulo": titulo, "url_volver": url_volver}
    return render(request, "inventario/formulario.html", contexto)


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
                    registrar_movimiento(
                        item, tipo, cantidad, request.user, motivo,
                        costo_unitario=form.cleaned_data.get("costo_unitario"), causa=form.cleaned_data["causa"],
                    )
            except StockInsuficiente as error:
                form.add_error("cantidad", str(error))
            else:
                messages.success(request, f"Stock actualizado. Stock actual: {item.stock}.")
                return redirect(request.path)
    else:
        form = MovimientoForm(permitir_ajuste=permitir_ajuste)

    url_kardex = None
    if permitir_ajuste:
        nombre_url = "inventario:kardex_producto" if isinstance(item, Producto) else "inventario:kardex_carta"
        url_kardex = reverse(nombre_url, args=[item.pk])
    ultimos = list(movimientos.select_related("usuario")[:20])
    if request.user.es_vendedor:
        from gestion.solicitudes import movimiento_corregible
        for movimiento in ultimos:
            movimiento.corregible = movimiento_corregible(movimiento, request.user)
    contexto = {"item": item, "nombre": nombre, "form": form, "movimientos": ultimos, "url_kardex": url_kardex}
    return render(request, "inventario/movimiento.html", contexto)


@solo_administrador
def lista_movimientos(request):
    """Historial de todos los movimientos con filtros (fechas, tipo, causa, usuario, producto o carta)
    y exportación a Excel con los mismos filtros."""
    movimientos = MovimientoStock.objects.select_related("producto", "stock_carta__carta", "usuario")
    desde = fecha_valida(request.GET.get("desde"))
    hasta = fecha_valida(request.GET.get("hasta"))
    if desde:
        movimientos = movimientos.filter(fecha__date__gte=desde)
    if hasta:
        movimientos = movimientos.filter(fecha__date__lte=hasta)
    tipo = request.GET.get("tipo")
    if tipo in MovimientoStock.Tipo.values:
        movimientos = movimientos.filter(tipo=tipo)
    causa = request.GET.get("causa")
    if causa in MovimientoStock.Causa.values:
        movimientos = movimientos.filter(causa=causa)
    movimientos = filtrar_ids(movimientos, request, "usuario")
    movimientos = buscar(
        movimientos, request.GET.get("busqueda", "")[:100], "producto__nombre", "producto__sku",
        "stock_carta__carta__nombre", "stock_carta__carta__codigo", "referencia",
    )

    if request.GET.get("exportar"):
        filas = [
            [m.fecha, str(m.item), m.get_tipo_display(), m.get_causa_display() if m.causa else "", m.cantidad,
             m.stock_anterior, m.stock_nuevo, m.costo_unitario, m.motivo, m.referencia,
             m.usuario.username if m.usuario else ""]
            for m in movimientos
        ]
        return respuesta_excel("movimientos", [Hoja(
            "Movimientos", ["Fecha", "Ítem", "Tipo", "Causa", "Cambio", "Stock anterior", "Stock nuevo",
                            "Costo unitario", "Motivo", "Referencia", "Usuario"],
            filas, pesos=["Costo unitario"],
            titulo_largo="Movimientos de stock (entradas en positivo, salidas en negativo)",
            filtros=describir_filtros(request),
        )])

    contexto = {
        "pagina": paginar(request, movimientos),
        "tipos": MovimientoStock.Tipo.choices,
        "causas": MovimientoStock.Causa.choices,
        "usuarios": Usuario.objects.filter(rol__in=[Usuario.Rol.ADMINISTRADOR, Usuario.Rol.VENDEDOR]).order_by("username"),
    }
    return render(request, "inventario/lista_movimientos.html", contexto)


# --- Apertura de sellado ---


@solo_personal
def lista_aperturas(request):
    aperturas = Apertura.objects.select_related("producto", "usuario")
    pagina = paginar(request, aperturas)
    return render(request, "inventario/lista_aperturas.html", {"pagina": pagina})


@solo_personal
def crear_apertura(request):
    if request.method == "POST":
        form = AperturaForm(request.POST)
        if form.is_valid():
            try:
                with transaction.atomic():
                    apertura = form.save(commit=False)
                    apertura.usuario = request.user
                    apertura.save()
                    registrar_movimiento(
                        apertura.producto, MovimientoStock.Tipo.APERTURA, apertura.cantidad, request.user,
                        motivo=f"Apertura {apertura.folio}", referencia=apertura.folio,
                    )
            except StockInsuficiente as error:
                form.add_error("cantidad", str(error))
            else:
                messages.success(request, f"Apertura {apertura.folio} registrada. Ahora ingresa las cartas obtenidas.")
                return redirect("inventario:detalle_apertura", pk=apertura.pk)
    else:
        form = AperturaForm(initial={"producto": request.GET.get("producto")})

    return render(request, "inventario/apertura_form.html", {"form": form})


@solo_personal
def detalle_apertura(request, pk):
    """Muestra la apertura y permite ingresar las cartas obtenidas, en tandas."""
    apertura = get_object_or_404(Apertura.objects.select_related("producto", "usuario"), pk=pk)

    if request.method == "POST":
        formset = CartasAperturaFormSet(request.POST)
        filas = []
        if formset.is_valid():
            filas = [form.cleaned_data for form in formset if form.has_changed()]
            if not filas:
                messages.error(request, "No ingresaste ninguna carta.")
        if filas:
            with transaction.atomic():
                for datos in filas:
                    stock_carta = datos["stock_carta"] or StockCarta.objects.get_or_create(
                        carta=datos["carta"], estado=datos["estado"],
                        defaults={"precio": datos["precio"]},
                    )[0]
                    registrar_movimiento(
                        stock_carta, MovimientoStock.Tipo.ENTRADA, datos["cantidad"], request.user,
                        motivo=f"Apertura {apertura.folio}", referencia=apertura.folio,
                    )
            total = sum(datos["cantidad"] for datos in filas)
            messages.success(request, f"Se ingresaron {total} cartas a la apertura {apertura.folio}.")
            return redirect("inventario:detalle_apertura", pk=apertura.pk)
    else:
        formset = CartasAperturaFormSet()

    movimientos = apertura.movimientos_cartas()
    contexto = {
        "apertura": apertura,
        "movimientos": movimientos,
        "total_cartas": sum(movimiento.cantidad for movimiento in movimientos),
        "formset": formset,
    }
    return render(request, "inventario/detalle_apertura.html", contexto)


# --- Códigos QR ---


def precio_publico(request, pk):
    """Dirección corta que lleva el QR pegado en el protector (/inventario/p/<id>/). No requiere iniciar sesión.

    Abre la ficha de la carta en la tienda web, con el estado de la etiqueta destacado, para comprarla ahí
    mismo. Las etiquetas ya impresas siguen funcionando porque la dirección del QR no cambia.
    """
    stock_carta = get_object_or_404(StockCarta, pk=pk, carta__activo=True)
    return redirect(f"{reverse('tienda:detalle_carta', args=[stock_carta.carta_id])}?estado={stock_carta.estado}")


@puede_imprimir_qr
def seleccionar_qr(request):
    stocks = StockCarta.objects.filter(carta__activo=True).select_related("carta", "carta__expansion")
    if request.GET.get("con_stock", "1") == "1":
        stocks = stocks.filter(stock__gt=0)
    stocks = buscar(stocks, request.GET.get("busqueda", ""), "carta__codigo", "carta__nombre")
    expansion = id_valido(request.GET.get("expansion"))
    if expansion:
        stocks = stocks.filter(carta__expansion_id=expansion)

    contexto = {
        "pagina": paginar(request, stocks),
        "expansiones": Expansion.objects.all(),
    }
    return render(request, "inventario/seleccionar_qr.html", contexto)


@puede_imprimir_qr
def imprimir_qr(request):
    """Hoja de etiquetas. Recibe ?s=<id>&c<id>=<copias> por cada carta elegida (solo lectura: GET)."""
    ids = [valor for valor in request.GET.getlist("s") if valor.isdigit()]
    stocks = StockCarta.objects.filter(pk__in=ids).select_related("carta")

    etiquetas = []
    for stock_carta in stocks:
        copias = request.GET.get(f"c{stock_carta.pk}", "1")
        copias = min(max(int(copias), 0), 100) if copias.isdigit() else 1
        if copias:
            etiqueta = {"stock_carta": stock_carta, "qr": qr.svg(qr.url_publica(request, stock_carta))}
            etiquetas.extend([etiqueta] * copias)

    if not etiquetas:
        messages.error(request, "Selecciona al menos una carta.")
        return redirect("inventario:seleccionar_qr")
    if len(etiquetas) > MAX_ETIQUETAS:
        messages.error(request, f"Máximo {MAX_ETIQUETAS} etiquetas por hoja.")
        return redirect("inventario:seleccionar_qr")

    contexto = {"etiquetas": etiquetas, "sin_sitio_url": not settings.SITIO_URL}
    return render(request, "inventario/imprimir_qr.html", contexto)


# --- Importación Excel ---


# Cada importación en dos pasos: se sube y revisa el archivo (vista previa) y después se confirma
IMPORTACIONES = {
    "productos": {
        "titulo": "Importar productos", "plantilla": "inventario:plantilla_productos",
        "leer": leer_productos, "revisar": revisar_productos, "vista_previa": vista_previa_productos,
        "aplicar": aplicar_productos,
    },
    "cartas": {
        "titulo": "Importar cartas", "plantilla": "inventario:plantilla_cartas",
        "leer": leer_cartas, "revisar": revisar_cartas, "vista_previa": vista_previa_cartas,
        "aplicar": aplicar_cartas,
    },
}
MAX_FILAS_PREVIA = 300


def _vista_importar(request, tipo):
    """1. Subir: se revisa el archivo sin guardar y sus filas quedan en la sesión.
    2. Vista previa (GET): qué se va a crear o cambiar.
    3. Confirmar: se revisa otra vez (algo pudo cambiar entre medio) y se guarda todo junto. O cancelar.
    """
    importacion = IMPORTACIONES[tipo]
    clave = f"importacion_{tipo}"
    errores = []
    form = ImportarForm()

    if request.method == "POST" and "cancelar" in request.POST:
        request.session.pop(clave, None)
        messages.info(request, "Importación cancelada: no se guardó nada.")
        return redirect(request.path)

    if request.method == "POST" and "confirmar" in request.POST:
        pendiente = request.session.pop(clave, None)
        if pendiente is None:  # ej. se presionó «Confirmar» dos veces
            messages.warning(request, "No hay una importación por confirmar. Sube el archivo de nuevo.")
            return redirect(request.path)
        try:
            resumen = importacion["aplicar"](importacion["revisar"](pendiente["filas"]), request.user)
        except ErrorImportacion as error:
            errores = error.errores
        else:
            detalle = ", ".join(f"{clave_resumen.replace('_', ' ')}: {valor}" for clave_resumen, valor in resumen.items())
            messages.success(request, f"Importación completada ({detalle}).")
            return redirect(request.path)

    elif request.method == "POST":
        request.session.pop(clave, None)  # un archivo nuevo reemplaza la vista previa anterior
        form = ImportarForm(request.POST, request.FILES)
        if form.is_valid():
            archivo = form.cleaned_data["archivo"]
            try:
                filas = importacion["leer"](archivo)
                importacion["revisar"](filas)
            except ErrorImportacion as error:
                errores = error.errores
            else:
                request.session[clave] = {"archivo": archivo.name, "filas": filas}
                return redirect(request.path)

    previa = None
    pendiente = request.session.get(clave)
    if pendiente and not errores:
        try:
            previa = importacion["vista_previa"](importacion["revisar"](pendiente["filas"]))
        except ErrorImportacion as error:  # algo cambió desde que se subió el archivo
            request.session.pop(clave, None)
            errores = error.errores

    contexto = {
        "form": form,
        "tipo": tipo,
        "titulo": importacion["titulo"],
        "plantilla_url": importacion["plantilla"],
        "errores": errores[:MAX_ERRORES_VISIBLES],
        "errores_ocultos": max(len(errores) - MAX_ERRORES_VISIBLES, 0),
        "previa": previa,
        "archivo": pendiente["archivo"] if previa else "",
    }
    if previa:
        contexto["filas_previa"] = previa["filas"][:MAX_FILAS_PREVIA]
        contexto["filas_ocultas"] = max(len(previa["filas"]) - MAX_FILAS_PREVIA, 0)
    return render(request, "inventario/importar.html", contexto)


@solo_administrador
def imagenes_cartas(request):
    """Sube de una vez las imágenes de muchas cartas (varias imágenes o un .zip), nombradas con su código."""
    resultado = None
    form = ImagenesCartasForm()
    if request.method == "POST":
        form = ImagenesCartasForm(request.POST, request.FILES)
        if form.is_valid():
            try:
                resultado = asignar_imagenes(form.cleaned_data["archivos"])
            except ErrorImagenes as error:
                form.add_error("archivos", str(error))
            else:
                if resultado["asignadas"]:
                    messages.success(request, f"Se cargaron {len(resultado['asignadas'])} imágenes.")
                else:
                    messages.warning(request, "No se cargó ninguna imagen: revisa los nombres de los archivos.")
                form = ImagenesCartasForm()

    cartas = Carta.objects.filter(activo=True)
    sin_imagen = cartas.filter(imagen="").select_related("expansion").order_by("codigo", "variante")
    contexto = {
        "form": form,
        "resultado": resultado,
        "total_cartas": cartas.count(),
        "sin_imagen": sin_imagen,
        "total_sin_imagen": sin_imagen.count(),
        "total_con_imagen": cartas.exclude(imagen="").count(),
        "max_archivos": MAX_ARCHIVOS_SUBIDA,
    }
    return render(request, "inventario/imagenes_cartas.html", contexto)


@solo_administrador
def importar_productos_excel(request):
    return _vista_importar(request, "productos")


@solo_administrador
def importar_cartas_excel(request):
    return _vista_importar(request, "cartas")


def _descargar(libro, nombre):
    respuesta = HttpResponse(content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    respuesta["Content-Disposition"] = f'attachment; filename="{nombre}"'
    libro.save(respuesta)
    return respuesta


@solo_personal
def descargar_plantilla_productos(request):
    return _descargar(plantilla_productos(), "plantilla_productos.xlsx")


@solo_personal
def descargar_plantilla_cartas(request):
    return _descargar(plantilla_cartas(), "plantilla_cartas.xlsx")


# --- Proveedores y recepciones (solo administrador: incluyen costos) ---


@solo_administrador
def lista_proveedores(request):
    proveedores = Proveedor.objects.annotate(total_recepciones=Count("recepciones")).order_by("-activo", "nombre")
    return render(request, "inventario/lista_proveedores.html", {"pagina": paginar(request, proveedores)})


@solo_administrador
def crear_proveedor(request):
    return _guardar_formulario(
        request, ProveedorForm, None, "Nuevo proveedor", "inventario:lista_proveedores", "Proveedor {} creado."
    )


@solo_administrador
def editar_proveedor(request, pk):
    proveedor = get_object_or_404(Proveedor, pk=pk)
    return _guardar_formulario(
        request, ProveedorForm, proveedor, f"Editar {proveedor.nombre}", "inventario:lista_proveedores",
        "Proveedor {} actualizado.",
    )


@solo_administrador
@require_POST
def cambiar_estado_proveedor(request, pk):
    """Un proveedor desactivado no aparece al registrar recepciones; su historial se conserva."""
    proveedor = get_object_or_404(Proveedor, pk=pk)
    proveedor.activo = estado_pedido(request, proveedor.activo)
    proveedor.save(update_fields=["activo"])
    messages.success(request, f"Proveedor {proveedor.nombre} {'activado' if proveedor.activo else 'desactivado'}.")
    return redirect("inventario:lista_proveedores")


@solo_administrador
def lista_recepciones(request):
    recepciones = Recepcion.objects.select_related("proveedor", "usuario")
    proveedor = id_valido(request.GET.get("proveedor"))
    if proveedor:
        recepciones = recepciones.filter(proveedor_id=proveedor)
    contexto = {
        "pagina": paginar(request, recepciones),
        "proveedores": Proveedor.objects.all(),
    }
    return render(request, "inventario/lista_recepciones.html", contexto)


@solo_administrador
def crear_recepcion(request):
    if request.method == "POST":
        form = RecepcionForm(request.POST)
        formset = LineasRecepcionFormSet(request.POST, prefix="lineas", form_kwargs={"costos": ultimos_costos()})
        if form.is_valid() and formset.is_valid():
            lineas = [
                (f.cleaned_data["producto"], f.cleaned_data["cantidad"], f.cleaned_data["costo_unitario"])
                for f in formset if f.cleaned_data.get("producto")
            ]
            datos = form.cleaned_data
            try:
                recepcion = registrar_recepcion(
                    datos["proveedor"], datos["documento"], datos["fecha_documento"], lineas, request.user,
                    datos["observacion"],
                )
            except RecepcionError as error:
                messages.error(request, str(error))
            else:
                messages.success(request, f"Recepción {recepcion.folio} registrada: el stock y los costos quedaron al día.")
                return redirect("inventario:detalle_recepcion", pk=recepcion.pk)
    else:
        form = RecepcionForm(initial={"fecha_documento": timezone.localdate()})
        formset = LineasRecepcionFormSet(prefix="lineas", form_kwargs={"costos": ultimos_costos()})
    return render(request, "inventario/recepcion_form.html", {"form": form, "formset": formset})


@solo_administrador
def detalle_recepcion(request, pk):
    recepcion = get_object_or_404(Recepcion.objects.select_related("proveedor", "usuario"), pk=pk)
    detalles = recepcion.detalles.select_related("producto")
    return render(request, "inventario/detalle_recepcion.html", {"recepcion": recepcion, "detalles": detalles})


# --- Kardex (solo administrador: muestra costos) ---


def _kardex(request, item, nombre, url_volver):
    """Tarjeta de existencias: cada entrada y salida con el saldo que dejó y su costo.

    El saldo es el stock_nuevo guardado en cada movimiento (no se recalcula), así el kardex
    siempre coincide con lo que ocurrió aunque después cambien los datos del producto.
    """
    movimientos = item.movimientos.select_related("usuario").order_by("fecha", "id")
    desde = fecha_valida(request.GET.get("desde"))
    hasta = fecha_valida(request.GET.get("hasta"))
    if desde:
        movimientos = movimientos.filter(fecha__date__gte=desde)
    if hasta:
        movimientos = movimientos.filter(fecha__date__lte=hasta)

    if request.GET.get("exportar"):
        filas = [
            [
                m.fecha, m.get_tipo_display(), m.get_causa_display() if m.causa else "", m.referencia,
                m.cantidad if m.cantidad > 0 else "", -m.cantidad if m.cantidad < 0 else "", m.stock_nuevo,
                m.costo_unitario, m.motivo, m.usuario.username if m.usuario else "",
            ]
            for m in movimientos
        ]
        return respuesta_excel("kardex", [Hoja(
            "Kardex", ["Fecha", "Tipo", "Causa", "Referencia", "Entrada", "Salida", "Saldo", "Costo unitario",
                       "Motivo", "Usuario"],
            filas, pesos=["Costo unitario"], totales=["Entrada", "Salida"],
            titulo_largo=f"Kardex de {nombre}", filtros=describir_filtros(request),
        )])

    totales = movimientos.aggregate(
        entradas=Sum("cantidad", filter=Q(cantidad__gt=0)), salidas=Sum("cantidad", filter=Q(cantidad__lt=0)),
    )
    contexto = {
        "item": item, "nombre": nombre, "url_volver": url_volver,
        "pagina": paginar(request, movimientos),
        "entradas": totales["entradas"] or 0, "salidas": -(totales["salidas"] or 0),
        "valor_costo": item.stock * item.costo_promedio,
    }
    return render(request, "inventario/kardex.html", contexto)


@solo_administrador
def kardex_producto(request, pk):
    producto = get_object_or_404(Producto, pk=pk)
    return _kardex(request, producto, str(producto), reverse("inventario:lista_productos"))


@solo_administrador
def kardex_carta(request, pk):
    stock_carta = get_object_or_404(StockCarta.objects.select_related("carta"), pk=pk)
    return _kardex(request, stock_carta, str(stock_carta), reverse("inventario:detalle_carta", args=[stock_carta.carta_id]))


# --- Aviso de duplicados mientras se llena un formulario (static/js/validaciones.js) ---


@solo_personal
def verificar_duplicado(request):
    """Responde en JSON si un dato ya existe, para avisar antes de llenar todo el formulario.

    GET tipo=carta|producto|expansion|categoria|proveedor, valor=…, junto=… (variante de la carta),
    excluir=pk (al editar). Solo es un aviso: el formulario igual rechaza el duplicado al guardar.
    """
    tipo = request.GET.get("tipo", "")
    valor = " ".join(request.GET.get("valor", "").split())[:150]
    excluir = id_valido(request.GET.get("excluir"))
    encontrado, enlace, texto = None, "", ""
    if valor:
        if tipo == "carta":
            variante = request.GET.get("junto") or Carta.Variante.NORMAL
            encontrado = Carta.objects.filter(codigo__iexact=valor, variante=variante).exclude(pk=excluir).first()
            if encontrado:
                texto = f"La carta {encontrado} ya existe."
                enlace = reverse("inventario:detalle_carta", args=[encontrado.pk])
        elif tipo == "producto":
            encontrado = productos_de_tienda().filter(nombre__iexact=valor, activo=True).exclude(pk=excluir).first()
            if encontrado:
                texto = f"Ya existe el producto «{encontrado.nombre}» ({encontrado.sku})."
                enlace = f"{reverse('inventario:lista_productos')}?busqueda={encontrado.sku}"
        elif tipo == "expansion":
            encontrado = Expansion.objects.filter(codigo__iexact=valor).exclude(pk=excluir).first()
            if encontrado:
                texto = f"La expansión {encontrado} ya existe."
                enlace = reverse("inventario:lista_expansiones")
        elif tipo == "categoria":
            encontrado = categorias_de_tienda().filter(nombre__iexact=valor).exclude(pk=excluir).first()
            if encontrado:
                texto = f"La categoría «{encontrado.nombre}» ya existe."
                enlace = reverse("inventario:lista_categorias")
        elif tipo == "proveedor":
            try:
                rut = normalizar_rut(valor)
            except ValidationError:
                rut = None
            encontrado = rut and Proveedor.objects.filter(rut=rut).exclude(pk=excluir).first()
            if encontrado:
                texto = f"Ya existe el proveedor {encontrado.nombre} con ese RUT."
                enlace = reverse("inventario:lista_proveedores")
    return JsonResponse({"existe": bool(encontrado), "mensaje": texto, "enlace": enlace})
