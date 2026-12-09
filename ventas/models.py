"""
Ventas de Emperor TCG: un solo modelo para el POS (local) y la tienda web.

IMPORTANTE: las ventas se crean y anulan SOLO con las funciones de
ventas/servicios.py, que descuentan/reponen el stock y calculan el IVA.
"""

from django.conf import settings
from django.db import models
from django.db.models import F, Q

from inventario.models import Producto, StockCarta


class Venta(models.Model):
    class Canal(models.TextChoices):
        POS = "POS", "Local (POS)"
        WEB = "WEB", "Tienda web"

    class Estado(models.TextChoices):
        PENDIENTE = "PENDIENTE", "Pendiente de pago"
        PAGADA = "PAGADA", "Pagada"
        ANULADA = "ANULADA", "Anulada"

    class MedioPago(models.TextChoices):
        EFECTIVO = "EFECTIVO", "Efectivo"
        DEBITO = "DEBITO", "Débito"
        CREDITO = "CREDITO", "Crédito"
        TRANSFERENCIA = "TRANSFERENCIA", "Transferencia"
        WEBPAY = "WEBPAY", "Webpay"

    class MedioReembolso(models.TextChoices):
        """Cómo se le devolvió el dinero al cliente. Solo EFECTIVO sale de la caja del local."""

        EFECTIVO = "EFECTIVO", "Efectivo (sale de la caja)"
        TRANSFERENCIA = "TRANSFERENCIA", "Transferencia"
        TARJETA = "TARJETA", "Reversa en la máquina de tarjetas"
        WEBPAY = "WEBPAY", "Anulación en Webpay"

    # null=True para que dos ventas recién creadas no choquen por un folio vacío ("")
    folio = models.CharField(max_length=20, unique=True, null=True, blank=True, editable=False)
    canal = models.CharField(max_length=3, choices=Canal.choices)
    estado = models.CharField(max_length=10, choices=Estado.choices, default=Estado.PENDIENTE)
    medio_pago = models.CharField(max_length=15, choices=MedioPago.choices)

    # Montos en pesos, IVA incluido. total = subtotal - descuento; neto + iva = total.
    subtotal = models.PositiveIntegerField(default=0)
    descuento = models.PositiveIntegerField(default=0)
    total = models.PositiveIntegerField(default=0)
    neto = models.PositiveIntegerField(default=0)
    iva = models.PositiveIntegerField(default=0)

    cliente = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="compras"
    )
    cliente_nombre = models.CharField(max_length=150, blank=True, help_text="Para clientes sin cuenta")
    vendedor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="ventas_registradas"
    )
    entregada = models.BooleanField(default=False, help_text="En la web: el cliente ya retiró en tienda")
    fecha = models.DateTimeField(auto_now_add=True)

    # Retiro en tienda (ventas web): pagada → lista para retiro → entregada
    fecha_lista_retiro = models.DateTimeField(null=True, blank=True)
    preparada_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="ventas_preparadas",
        help_text="Quién sacó los productos de bodega y dejó el pedido listo para retiro",
    )
    fecha_entrega = models.DateTimeField(null=True, blank=True)
    entregada_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="ventas_entregadas"
    )

    # Anulación
    fecha_anulacion = models.DateTimeField(null=True, blank=True)
    anulada_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="ventas_anuladas"
    )
    motivo_anulacion = models.CharField(max_length=255, blank=True)
    requiere_reembolso = models.BooleanField(
        default=False, help_text="Venta web pagada que se anuló (o sin stock al pagar): hay que devolver el dinero"
    )
    reembolsada = models.BooleanField(default=False, help_text="El dinero ya se devolvió al cliente")
    fecha_reembolso = models.DateTimeField(null=True, blank=True)
    reembolsada_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
        related_name="reembolsos_registrados",
    )
    medio_reembolso = models.CharField(
        max_length=15, choices=MedioReembolso.choices, blank=True,
        help_text="Cómo se devolvió el dinero. En efectivo se resta de la caja del día de la devolución.",
    )
    # Pago en efectivo en el local: con cuánto pagó el cliente (para el vuelto del comprobante)
    efectivo_recibido = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        verbose_name = "Venta"
        verbose_name_plural = "Ventas"
        ordering = ["-fecha", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(total=F("subtotal") - F("descuento")), name="venta_total_cuadra"
            ),
            models.CheckConstraint(condition=Q(total=F("neto") + F("iva")), name="venta_iva_cuadra"),
            models.CheckConstraint(
                condition=Q(reembolsada=False) | Q(requiere_reembolso=True), name="venta_reembolso_requerido"
            ),
        ]

    def __str__(self):
        return f"{self.folio} - ${self.total}"

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        # El folio se arma con el id, que la base de datos nunca repite
        if not self.folio:
            self.folio = f"V-{self.pk:06d}"
            Venta.objects.filter(pk=self.pk).update(folio=self.folio)

    @property
    def nombre_cliente(self):
        if self.cliente:
            return self.cliente.get_full_name() or self.cliente.username
        return self.cliente_nombre

    @property
    def vuelto(self):
        """Vuelto entregado en una venta pagada en efectivo (None si no se registró con cuánto pagó)."""
        if self.efectivo_recibido is None:
            return None
        return self.efectivo_recibido - self.total

    @property
    def estado_retiro(self):
        """En qué va el retiro en tienda de una venta web pagada ("" si no aplica)."""
        if self.canal != self.Canal.WEB or self.estado != self.Estado.PAGADA:
            return ""
        if self.entregada:
            return "Entregada"
        if self.fecha_lista_retiro:
            return "Lista para retiro"
        return "En preparación"


def ventas_con_retiro():
    """Ventas web con productos que el cliente retira en tienda.

    Excluye las inscripciones a torneos (su producto interno tiene un torneos.Torneo): no hay nada que retirar.
    """
    return Venta.objects.filter(canal=Venta.Canal.WEB).exclude(detalles__producto__torneo__isnull=False)


class DetalleVenta(models.Model):
    """Una línea de la venta: un producto sellado o una carta en un estado."""

    venta = models.ForeignKey(Venta, on_delete=models.CASCADE, related_name="detalles")
    producto = models.ForeignKey(Producto, on_delete=models.PROTECT, null=True, blank=True)
    stock_carta = models.ForeignKey(StockCarta, on_delete=models.PROTECT, null=True, blank=True)
    descripcion = models.CharField(max_length=255, help_text="Texto del ítem al momento de la venta")
    cantidad = models.PositiveIntegerField()
    precio_unitario = models.PositiveIntegerField(help_text="Precio al momento de la venta")
    subtotal = models.PositiveIntegerField()
    costo_unitario = models.PositiveIntegerField(
        null=True, blank=True, help_text="Costo promedio por unidad al descontar el stock (vacío = sin costo registrado)"
    )

    class Meta:
        verbose_name = "Detalle de venta"
        verbose_name_plural = "Detalles de venta"
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(producto__isnull=False, stock_carta__isnull=True)
                    | Q(producto__isnull=True, stock_carta__isnull=False)
                ),
                name="detalle_producto_o_carta",
            ),
            models.CheckConstraint(condition=Q(cantidad__gt=0), name="detalle_cantidad_positiva"),
            models.CheckConstraint(
                condition=Q(subtotal=F("cantidad") * F("precio_unitario")), name="detalle_subtotal_cuadra"
            ),
        ]

    def __str__(self):
        return f"{self.descripcion} x{self.cantidad}"

    @property
    def item(self):
        return self.producto or self.stock_carta


class AperturaCaja(models.Model):
    """Apertura de la caja física de un día: con cuánto efectivo (fondo) parte. Se crea con ventas/caja.py.

    Sin apertura no se puede vender en el local, pagar compras en efectivo ni registrar ingresos o retiros.
    """

    fecha = models.DateField(unique=True)
    efectivo_inicial = models.PositiveIntegerField(help_text="Fondo con que parte la caja (sencillo para vueltos)")
    observacion = models.CharField(max_length=255, blank=True)
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="aperturas_caja")
    fecha_creacion = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Apertura de caja"
        verbose_name_plural = "Aperturas de caja"
        ordering = ["-fecha"]

    def __str__(self):
        return f"Apertura {self.fecha:%d/%m/%Y}"


class MovimientoCaja(models.Model):
    """Entrada o salida de efectivo que no es una venta ni una compra: el dueño saca plata, se agrega sencillo,
    se paga un gasto, se deposita en el banco... Se crea con ventas/caja.py y no se edita ni se borra:
    un error se corrige con el movimiento contrario."""

    class Tipo(models.TextChoices):
        INGRESO = "INGRESO", "Ingreso de efectivo"
        RETIRO = "RETIRO", "Retiro de efectivo"

    class Motivo(models.TextChoices):
        # Ingresos
        SENCILLO = "SENCILLO", "Sencillo para vueltos"
        APORTE_DUENO = "APORTE_DUENO", "Aporte del dueño"
        OTRO_INGRESO = "OTRO_INGRESO", "Otro ingreso"
        # Retiros
        RETIRO_DUENO = "RETIRO_DUENO", "Retiro del dueño"
        DEPOSITO = "DEPOSITO", "Depósito en el banco"
        GASTO = "GASTO", "Pago de un gasto (insumos, aseo, delivery…)"
        PROVEEDOR = "PROVEEDOR", "Pago a un proveedor"
        OTRO_RETIRO = "OTRO_RETIRO", "Otro retiro"

    MOTIVOS_POR_TIPO = {
        Tipo.INGRESO: [Motivo.SENCILLO, Motivo.APORTE_DUENO, Motivo.OTRO_INGRESO],
        Tipo.RETIRO: [Motivo.RETIRO_DUENO, Motivo.DEPOSITO, Motivo.GASTO, Motivo.PROVEEDOR, Motivo.OTRO_RETIRO],
    }
    MOTIVOS_OTRO = {Motivo.OTRO_INGRESO, Motivo.OTRO_RETIRO}

    fecha_caja = models.DateField(help_text="Día de la caja en que se registró")
    tipo = models.CharField(max_length=10, choices=Tipo.choices)
    motivo = models.CharField(max_length=15, choices=Motivo.choices)
    monto = models.PositiveIntegerField()
    detalle = models.CharField(max_length=255, blank=True, help_text="Quién, para qué o número de comprobante")
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="movimientos_caja")
    fecha = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Movimiento de caja"
        verbose_name_plural = "Movimientos de caja"
        ordering = ["-fecha", "-id"]
        constraints = [
            models.CheckConstraint(condition=Q(monto__gt=0), name="movimiento_caja_monto_positivo"),
        ]

    def __str__(self):
        return f"{self.get_tipo_display()} {self.monto} ({self.fecha_caja:%d/%m/%Y})"


class CierreCaja(models.Model):
    """Cierre (arqueo) de la caja física de un día. Se crea solo con ventas/caja.py.

    Los totales son una foto al momento del cierre. Ventas = todas las del local registradas ese día
    (también las que después se anularon); lo devuelto a los clientes se descuenta aparte:

        esperado = inicial + ventas en efectivo + ingresos − retiros − devoluciones en efectivo − compras en efectivo
        diferencia = efectivo contado − esperado
    """

    fecha = models.DateField(unique=True)
    cantidad_ventas = models.PositiveIntegerField()
    total_efectivo = models.PositiveIntegerField()
    total_debito = models.PositiveIntegerField()
    total_credito = models.PositiveIntegerField()
    total_transferencia = models.PositiveIntegerField()
    compras_efectivo = models.PositiveIntegerField(
        default=0, help_text="Pagado en efectivo a clientes por sus cartas (sale de la caja)"
    )
    ingresos_efectivo = models.PositiveIntegerField(default=0, help_text="Ingresos de efectivo (sencillo, aportes)")
    retiros_efectivo = models.PositiveIntegerField(default=0, help_text="Retiros de efectivo (dueño, gastos, depósitos)")
    devoluciones_efectivo = models.PositiveIntegerField(default=0, help_text="Dinero devuelto a clientes en efectivo")
    efectivo_inicial = models.PositiveIntegerField(help_text="Fondo con que abrió la caja")
    efectivo_contado = models.PositiveIntegerField(help_text="Efectivo contado al cerrar")
    diferencia = models.IntegerField(help_text="Positivo: sobra. Negativo: falta.")
    observacion = models.CharField(max_length=255, blank=True)
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="cierres_caja")
    fecha_creacion = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Cierre de caja"
        verbose_name_plural = "Cierres de caja"
        ordering = ["-fecha"]
        constraints = [
            models.CheckConstraint(
                condition=Q(
                    diferencia=F("efectivo_contado") - F("efectivo_inicial") - F("total_efectivo")
                    - F("ingresos_efectivo") + F("retiros_efectivo") + F("devoluciones_efectivo")
                    + F("compras_efectivo")
                ),
                name="cierre_diferencia_cuadra_v2",
            ),
        ]

    def __str__(self):
        return f"Cierre {self.fecha:%d/%m/%Y}"

    @property
    def total_ventas(self):
        return self.total_efectivo + self.total_debito + self.total_credito + self.total_transferencia

    @property
    def diferencia_absoluta(self):
        return abs(self.diferencia)

    @property
    def efectivo_esperado(self):
        return (
            self.efectivo_inicial + self.total_efectivo + self.ingresos_efectivo - self.retiros_efectivo
            - self.devoluciones_efectivo - self.compras_efectivo
        )


class ReaperturaCaja(models.Model):
    """Registro de cada vez que el administrador reabre la caja del día (ventas/caja.py: reabrir_caja).

    El cierre se borra para poder seguir vendiendo y cerrar de nuevo, pero aquí queda una copia de lo
    que decía, quién lo reabrió, cuándo y por qué.
    """

    fecha_caja = models.DateField(help_text="Día de la caja que se reabrió")
    motivo = models.CharField(max_length=255)
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="reaperturas_caja")
    fecha = models.DateTimeField(auto_now_add=True)
    # Copia del cierre anulado
    cerrado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="cierres_reabiertos"
    )
    fecha_cierre = models.DateTimeField()
    total_ventas = models.PositiveIntegerField()
    efectivo_contado = models.PositiveIntegerField()
    diferencia = models.IntegerField()

    class Meta:
        verbose_name = "Reapertura de caja"
        verbose_name_plural = "Reaperturas de caja"
        ordering = ["-fecha"]

    def __str__(self):
        return f"Reapertura {self.fecha_caja:%d/%m/%Y} por {self.usuario}"
