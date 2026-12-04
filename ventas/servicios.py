"""
ÚNICO lugar donde se crean, confirman y anulan ventas (POS y web).

Uso desde el POS:

    venta = crear_venta([(producto, 1), (stock_carta, 2)], request.user,
                        canal=Venta.Canal.POS, medio_pago=Venta.MedioPago.EFECTIVO)

Uso desde la tienda web (decisión 6 de CLAUDE.md):

    venta = crear_venta_pendiente(lineas, cliente=request.user)   # antes de ir a Webpay
    ...
    if not confirmar_pago(venta):                                  # al volver de Webpay con pago OK
        ...  # sin stock: la venta quedó ANULADA con requiere_reembolso=True

Las funciones lanzan StockInsuficiente (de inventario) o VentaError.
"""

from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from config.correos import enviar_correo_al_confirmar, url_absoluta
from inventario.models import MovimientoStock, Producto, StockCarta
from inventario.stock import StockInsuficiente, registrar_movimiento

from .models import CierreCaja, DetalleVenta, Venta

TASA_IVA = Decimal("1.19")


class VentaError(Exception):
    """Error de negocio al crear o anular una venta (carrito vacío, descuento inválido, etc.)."""


def calcular_iva(total):
    """Separa un total con IVA incluido en (neto, iva). Ej: 11900 → (10000, 1900)."""
    neto = int((Decimal(total) / TASA_IVA).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    return neto, total - neto


def describir(item):
    """Texto que queda guardado en el detalle de la venta."""
    if isinstance(item, Producto):
        return f"{item.sku} {item.nombre}"
    return f"{item.carta} · {item.estado}"


def _ordenar_lineas(lineas):
    """Valida las líneas y las ordena siempre igual: evita bloqueos cruzados entre dos ventas."""
    if not lineas:
        raise VentaError("La venta no tiene productos.")
    for item, cantidad in lineas:
        if not isinstance(item, (Producto, StockCarta)):
            raise VentaError("Solo se pueden vender productos o cartas.")
        if cantidad <= 0:
            raise VentaError("Las cantidades deben ser mayores a 0.")
    return sorted(lineas, key=lambda linea: (type(linea[0]).__name__, linea[0].pk))


def _crear_detalles(venta, lineas):
    """Crea los detalles con el precio actual y devuelve el subtotal."""
    subtotal = 0
    for item, cantidad in lineas:
        detalle = DetalleVenta.objects.create(
            venta=venta,
            producto=item if isinstance(item, Producto) else None,
            stock_carta=item if isinstance(item, StockCarta) else None,
            descripcion=describir(item),
            cantidad=cantidad,
            precio_unitario=item.precio,
            subtotal=item.precio * cantidad,
        )
        subtotal += detalle.subtotal
    return subtotal


def _guardar_totales(venta, subtotal, descuento):
    if descuento < 0 or descuento > subtotal:
        raise VentaError("El descuento no puede ser negativo ni mayor al subtotal.")
    venta.subtotal = subtotal
    venta.descuento = descuento
    venta.total = subtotal - descuento
    venta.neto, venta.iva = calcular_iva(venta.total)
    venta.save(update_fields=["subtotal", "descuento", "total", "neto", "iva"])


def _descontar_stock(venta, usuario):
    for detalle in venta.detalles.select_related("producto", "stock_carta"):
        movimiento = registrar_movimiento(
            detalle.item, MovimientoStock.Tipo.VENTA, detalle.cantidad, usuario,
            motivo=f"Venta {venta.folio}", referencia=venta.folio,
        )
        # Costo con que salió (promedio del momento): base de la ganancia en reportes
        detalle.costo_unitario = movimiento.costo_unitario
        detalle.save(update_fields=["costo_unitario"])


@transaction.atomic
def crear_venta(lineas, vendedor, *, canal, medio_pago, descuento=0, cliente=None, cliente_nombre=""):
    """Venta pagada en el momento (POS). Descuenta el stock; si algo falla no se guarda nada.

    `lineas`: lista de (Producto o StockCarta, cantidad).
    """
    lineas = _ordenar_lineas(lineas)
    if canal == Venta.Canal.POS and CierreCaja.objects.filter(fecha=timezone.localdate()).exists():
        raise VentaError("La caja de hoy ya está cerrada. Pida al administrador reabrirla.")
    venta = Venta.objects.create(
        canal=canal, estado=Venta.Estado.PAGADA, medio_pago=medio_pago,
        cliente=cliente, cliente_nombre=cliente_nombre, vendedor=vendedor,
        entregada=(canal == Venta.Canal.POS),
    )
    _guardar_totales(venta, _crear_detalles(venta, lineas), descuento)
    _descontar_stock(venta, vendedor)
    return venta


@transaction.atomic
def crear_venta_pendiente(lineas, cliente):
    """Venta web antes de pagar: revisa stock pero todavía NO lo descuenta."""
    lineas = _ordenar_lineas(lineas)
    for item, cantidad in lineas:
        if cantidad > item.stock:
            raise StockInsuficiente(f"No hay stock suficiente de {describir(item)}.")

    venta = Venta.objects.create(
        canal=Venta.Canal.WEB, estado=Venta.Estado.PENDIENTE,
        medio_pago=Venta.MedioPago.WEBPAY, cliente=cliente,
    )
    _guardar_totales(venta, _crear_detalles(venta, lineas), 0)
    return venta


@transaction.atomic
def confirmar_pago(venta):
    """Pago web aprobado: descuenta el stock y marca la venta como pagada.

    Devuelve True si quedó pagada. Si ya no hay stock, devuelve False y deja la
    venta ANULADA con requiere_reembolso=True (nunca se marca pagada sin stock).
    """
    venta = Venta.objects.select_for_update().get(pk=venta.pk)
    if venta.estado != Venta.Estado.PENDIENTE:
        raise VentaError(f"La venta {venta.folio} no está pendiente de pago.")

    try:
        with transaction.atomic():  # si falla, se deshacen solo los descuentos de stock
            _descontar_stock(venta, venta.cliente)
    except StockInsuficiente:
        venta.estado = Venta.Estado.ANULADA
        venta.requiere_reembolso = True
        venta.fecha_anulacion = timezone.now()
        venta.motivo_anulacion = "Sin stock al confirmar el pago"
        venta.save(update_fields=["estado", "requiere_reembolso", "fecha_anulacion", "motivo_anulacion"])
        _avisar_pago(venta, "No pudimos completar tu compra {folio}", "pago_sin_stock")
        return False

    venta.estado = Venta.Estado.PAGADA
    venta.save(update_fields=["estado"])
    _avisar_pago(venta, "Compra {folio} confirmada", "compra_confirmada")
    return True


def _avisar_pago(venta, asunto, plantilla):
    """Correo al cliente con el resultado de su pago web (compra o inscripción a torneo)."""
    if not (venta.cliente and venta.cliente.email):
        return
    enviar_correo_al_confirmar(
        venta.cliente.email, asunto.format(folio=venta.folio), plantilla,
        {
            "venta": venta,
            "inscripcion": getattr(venta, "inscripcion", None),
            "enlace": url_absoluta(reverse("ventas:detalle_compra", args=[venta.pk])),
        },
    )


@transaction.atomic
def anular_venta(venta, usuario, motivo):
    """Anula una venta. Si estaba pagada, repone el stock."""
    if not motivo:
        raise VentaError("Debe indicar el motivo de la anulación.")

    venta = Venta.objects.select_for_update().get(pk=venta.pk)
    if venta.estado == Venta.Estado.ANULADA:
        raise VentaError(f"La venta {venta.folio} ya está anulada.")

    if venta.estado == Venta.Estado.PAGADA:
        for detalle in venta.detalles.select_related("producto", "stock_carta"):
            registrar_movimiento(
                detalle.item, MovimientoStock.Tipo.ANULACION, detalle.cantidad, usuario,
                motivo=f"Anulación de venta {venta.folio}", referencia=venta.folio,
            )
        # Lo pagado en línea se devuelve por transferencia: queda en la lista de reembolsos pendientes
        if venta.canal == Venta.Canal.WEB:
            venta.requiere_reembolso = True

    venta.estado = Venta.Estado.ANULADA
    venta.fecha_anulacion = timezone.now()
    venta.anulada_por = usuario
    venta.motivo_anulacion = motivo
    venta.save(update_fields=["estado", "fecha_anulacion", "anulada_por", "motivo_anulacion", "requiere_reembolso"])
    return venta


# --- Retiro en tienda y reembolsos (ventas web) ---


def _venta_web_por_entregar(venta):
    venta = Venta.objects.select_for_update().get(pk=venta.pk)
    if venta.canal != Venta.Canal.WEB or venta.estado != Venta.Estado.PAGADA:
        raise VentaError(f"La venta {venta.folio} no es una compra web pagada.")
    if venta.entregada:
        raise VentaError(f"La venta {venta.folio} ya fue entregada.")
    return venta


@transaction.atomic
def marcar_lista_para_retiro(venta, usuario):
    """El pedido web está preparado (usuario sacó los productos de bodega) y el cliente ya puede pasar a buscarlo."""
    venta = _venta_web_por_entregar(venta)
    if venta.fecha_lista_retiro:
        raise VentaError(f"La venta {venta.folio} ya está lista para retiro.")
    venta.fecha_lista_retiro = timezone.now()
    venta.preparada_por = usuario
    venta.save(update_fields=["fecha_lista_retiro", "preparada_por"])
    if venta.cliente and venta.cliente.email:
        enviar_correo_al_confirmar(
            venta.cliente.email, f"Tu pedido {venta.folio} está listo para retiro", "pedido_listo",
            {
                "venta": venta,
                "detalles": [f"{d.cantidad} x {d.descripcion}" for d in venta.detalles.all()],
                "enlace": url_absoluta(reverse("ventas:detalle_compra", args=[venta.pk])),
            },
        )
    return venta


@transaction.atomic
def marcar_entregada(venta, usuario):
    """El cliente retiró su pedido web en la tienda.

    Si se entrega sin haberlo marcado «Lista», quien entrega también fue quien lo sacó de bodega.
    """
    venta = _venta_web_por_entregar(venta)
    ahora = timezone.now()
    if not venta.fecha_lista_retiro:
        venta.fecha_lista_retiro = ahora
        venta.preparada_por = usuario
    venta.entregada = True
    venta.fecha_entrega = ahora
    venta.entregada_por = usuario
    venta.save(update_fields=["entregada", "fecha_entrega", "entregada_por", "fecha_lista_retiro", "preparada_por"])
    return venta


@transaction.atomic
def marcar_reembolsada(venta, usuario):
    """Registra que el dinero de una venta web anulada ya se devolvió al cliente."""
    venta = Venta.objects.select_for_update().get(pk=venta.pk)
    if not venta.requiere_reembolso:
        raise VentaError(f"La venta {venta.folio} no requiere reembolso.")
    if venta.reembolsada:
        raise VentaError(f"La venta {venta.folio} ya fue reembolsada.")
    venta.reembolsada = True
    venta.fecha_reembolso = timezone.now()
    venta.reembolsada_por = usuario
    venta.save(update_fields=["reembolsada", "fecha_reembolso", "reembolsada_por"])
    return venta
