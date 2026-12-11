from django.conf import settings
from django.db import models
from django.db.models import Q

from inventario.models import Producto, StockCarta
from ventas.models import Venta
from ventas.servicios import describir


class ItemCarrito(models.Model):
    """Una línea del carrito web de un cliente: un producto sellado o un estado de carta (StockCarta).

    El carrito se guarda en la base de datos para que no se pierda al cerrar sesión o al cambiar de
    dispositivo. No aparta stock: el stock se revisa al agregar, al pagar y otra vez al confirmar el pago.
    """

    cliente = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="items_carrito")
    producto = models.ForeignKey(Producto, on_delete=models.CASCADE, null=True, blank=True, related_name="+")
    stock_carta = models.ForeignKey(StockCarta, on_delete=models.CASCADE, null=True, blank=True, related_name="+")
    cantidad = models.PositiveIntegerField()
    fecha = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Ítem del carrito"
        verbose_name_plural = "Ítems del carrito"
        ordering = ["fecha", "pk"]
        constraints = [
            models.CheckConstraint(
                condition=Q(producto__isnull=False, stock_carta__isnull=True)
                | Q(producto__isnull=True, stock_carta__isnull=False),
                name="itemcarrito_un_solo_item",
            ),
            models.CheckConstraint(condition=Q(cantidad__gte=1), name="itemcarrito_cantidad_positiva"),
            models.UniqueConstraint(
                fields=["cliente", "producto"], condition=Q(producto__isnull=False), name="itemcarrito_producto_unico"
            ),
            models.UniqueConstraint(
                fields=["cliente", "stock_carta"], condition=Q(stock_carta__isnull=False), name="itemcarrito_carta_unica"
            ),
        ]

    def __str__(self):
        return f"{self.cantidad} × {self.descripcion}"

    @property
    def item(self):
        return self.producto or self.stock_carta

    @property
    def descripcion(self):
        return describir(self.item)

    @property
    def subtotal(self):
        # Siempre con el precio actual: es el que se cobra al pagar
        return self.item.precio * self.cantidad

    @property
    def stock_disponible(self):
        """Lo que se puede comprar hoy (0 si el producto o la carta se dieron de baja o la venta está pausada)."""
        activo = self.producto.vendible if self.producto else self.stock_carta.carta.vendible
        return self.item.stock if activo else 0

    @property
    def falta_stock(self):
        return self.cantidad > self.stock_disponible


class PagoWebpay(models.Model):
    """Pago de una venta web con Webpay Plus (ambiente de integración de Transbank: sin dinero real).

    Lo crean y actualizan solo las funciones de tienda/webpay.py.
    """

    class Origen(models.TextChoices):
        CARRITO = "CARRITO", "Compra del carrito"
        INSCRIPCION = "INSCRIPCION", "Inscripción a torneo"

    class Estado(models.TextChoices):
        INICIADO = "INICIADO", "Iniciado"  # el cliente fue enviado a Webpay y aún no vuelve
        APROBADO = "APROBADO", "Aprobado"
        RECHAZADO = "RECHAZADO", "Rechazado"
        ANULADO = "ANULADO", "Anulado"  # el cliente canceló, se agotó el tiempo o abandonó el pago

    venta = models.OneToOneField(Venta, on_delete=models.PROTECT, related_name="pago_webpay")
    origen = models.CharField(max_length=12, choices=Origen.choices)
    orden_compra = models.CharField(max_length=26, unique=True, help_text="Folio de la venta enviado a Transbank")
    token = models.CharField(max_length=64, unique=True)
    monto = models.PositiveIntegerField()
    estado = models.CharField(max_length=10, choices=Estado.choices, default=Estado.INICIADO)
    # Datos que entrega Transbank al confirmar
    codigo_respuesta = models.IntegerField(null=True, blank=True, help_text="0 = aprobado")
    codigo_autorizacion = models.CharField(max_length=10, blank=True)
    tipo_pago = models.CharField(max_length=2, blank=True, help_text="VD débito, VN crédito, VC/SI/S2/NC cuotas, VP prepago")
    cuotas = models.PositiveSmallIntegerField(default=0)
    ultimos_digitos = models.CharField(max_length=4, blank=True)
    fecha = models.DateTimeField(auto_now_add=True)
    fecha_respuesta = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Pago Webpay"
        verbose_name_plural = "Pagos Webpay"
        ordering = ["-fecha"]

    def __str__(self):
        return f"{self.orden_compra} - {self.get_estado_display()}"


class Deseo(models.Model):
    """Carta que un cliente quiere comprar. Se le avisa por correo cuando vuelve a haber stock.

    esperando_stock=True mientras la carta está agotada; al llegar stock se avisa una vez y pasa a False.
    Si la carta se vuelve a agotar, el deseo vuelve a esperar (tienda/deseos.py).
    """

    cliente = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="deseos")
    carta = models.ForeignKey("inventario.Carta", on_delete=models.CASCADE, related_name="deseos")
    esperando_stock = models.BooleanField(default=True)
    fecha_aviso = models.DateTimeField(null=True, blank=True, help_text="Último aviso de stock enviado")
    fecha = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Deseo"
        verbose_name_plural = "Lista de deseos"
        ordering = ["-fecha"]
        constraints = [models.UniqueConstraint(fields=["cliente", "carta"], name="deseo_unico_por_cliente")]

    def __str__(self):
        return f"{self.cliente} quiere {self.carta}"
