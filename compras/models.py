from functools import cached_property

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q, Sum
from django.utils import timezone

from inventario.models import Carta, StockCarta

# Estados de mejor a peor. Una carta cumple el mínimo si su estado es igual o mejor.
ESTADOS_DE_MEJOR_A_PEOR = [
    StockCarta.Estado.NM, StockCarta.Estado.LP, StockCarta.Estado.MP, StockCarta.Estado.HP, StockCarta.Estado.DANADA,
]


def estados_aceptados(estado_minimo):
    """Estados que cumplen el mínimo. Ej: mínimo LP → [NM, LP]."""
    return ESTADOS_DE_MEJOR_A_PEOR[: ESTADOS_DE_MEJOR_A_PEOR.index(estado_minimo) + 1]


def precio_referencia(carta):
    """Precio de venta NM en inglés: es la base de la oferta. None si la carta no lo tiene."""
    return (
        StockCarta.objects.filter(carta=carta, estado=StockCarta.Estado.NM)
        .values_list("precio", flat=True)
        .first()
    )


class CartaBuscada(models.Model):
    """Carta que la tienda quiere comprarle a sus clientes («Se busca»). Solo se compra lo publicado aquí.

    La oferta se calcula con el precio NM actual, así que cambia sola si cambia ese precio.
    """

    carta = models.ForeignKey(Carta, on_delete=models.PROTECT, related_name="busquedas")
    estado_minimo = models.CharField(
        max_length=3, choices=StockCarta.Estado.choices, default=StockCarta.Estado.NM,
        help_text="Peor estado que la tienda acepta",
    )
    cantidad = models.PositiveIntegerField(help_text="Unidades que la tienda quiere comprar")
    porcentaje = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(100)],
        help_text="Porcentaje máximo del precio de venta NM que paga la tienda (lo habitual: 50 a 85)",
    )
    vigente_hasta = models.DateTimeField(help_text="Después de esta fecha deja de mostrarse y no se puede agendar")
    destacada = models.BooleanField(default=False, help_text="Aparece en la sección «Se busca» del inicio")
    activa = models.BooleanField(default=True, help_text="Desmarcar para retirarla antes de que venza")
    creada_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    fecha_creacion = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Carta buscada"
        verbose_name_plural = "Cartas buscadas"
        ordering = ["-destacada", "vigente_hasta"]
        constraints = [
            models.CheckConstraint(
                condition=Q(porcentaje__gte=1, porcentaje__lte=100), name="cartabuscada_porcentaje_valido"
            ),
            models.CheckConstraint(condition=Q(cantidad__gte=1), name="cartabuscada_cantidad_positiva"),
        ]

    def __str__(self):
        return f"{self.carta} (mín. {self.estado_minimo})"

    @cached_property
    def precio_nm(self):
        return precio_referencia(self.carta)

    @property
    def monto_maximo(self):
        """Lo máximo que paga la tienda por unidad (en pesos)."""
        if not self.precio_nm:
            return 0
        return self.precio_nm * self.porcentaje // 100

    @cached_property
    def cantidad_comprada(self):
        return self.detalles_compra.aggregate(total=Sum("cantidad"))["total"] or 0

    @property
    def cantidad_pendiente(self):
        return max(0, self.cantidad - self.cantidad_comprada)

    @property
    def vigente(self):
        return self.activa and self.vigente_hasta > timezone.now() and self.cantidad_pendiente > 0

    @property
    def estados_aceptados(self):
        return estados_aceptados(self.estado_minimo)


class Cita(models.Model):
    """Visita agendada por un cliente para vender cartas buscadas. Un cliente por bloque horario."""

    class Estado(models.TextChoices):
        AGENDADA = "AGENDADA", "Agendada"
        ATENDIDA = "ATENDIDA", "Atendida con compra"
        SIN_COMPRA = "SIN_COMPRA", "Atendida sin compra"
        CANCELADA = "CANCELADA", "Cancelada"
        NO_ASISTIO = "NO_ASISTIO", "No asistió"

    cliente = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="citas")
    fecha_hora = models.DateTimeField(help_text="Inicio del bloque de 30 minutos")
    estado = models.CharField(max_length=10, choices=Estado.choices, default=Estado.AGENDADA)
    comentario = models.CharField(max_length=300, blank=True)
    fecha_creacion = models.DateTimeField(auto_now_add=True)
    # Quién cerró la visita: el vendedor que la atendió o la marcó, o el propio cliente si la canceló
    cerrada_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="citas_cerradas"
    )
    fecha_cierre = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["fecha_hora"]
        constraints = [
            # Una sola visita agendada por bloque (las canceladas liberan el horario)
            models.UniqueConstraint(
                fields=["fecha_hora"], condition=Q(estado="AGENDADA"), name="cita_un_cliente_por_bloque"
            ),
        ]

    def __str__(self):
        return f"{timezone.localtime(self.fecha_hora):%d/%m/%Y %H:%M} - {self.cliente}"

    @property
    def cancelada_por_el_cliente(self):
        return self.cerrada_por_id is not None and self.cerrada_por_id == self.cliente_id


class ItemCita(models.Model):
    """Carta buscada que el cliente dice que trae, y cuántas."""

    cita = models.ForeignKey(Cita, on_delete=models.CASCADE, related_name="items")
    carta_buscada = models.ForeignKey(CartaBuscada, on_delete=models.PROTECT, related_name="items_cita")
    cantidad = models.PositiveIntegerField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["cita", "carta_buscada"], name="itemcita_carta_unica"),
            models.CheckConstraint(condition=Q(cantidad__gte=1), name="itemcita_cantidad_positiva"),
        ]

    def __str__(self):
        return f"{self.cantidad} × {self.carta_buscada.carta}"


class Compra(models.Model):
    """Compra de cartas a un cliente, registrada en la tienda después de revisarlas (tasación)."""

    class MedioPago(models.TextChoices):
        EFECTIVO = "EFECTIVO", "Efectivo"
        TRANSFERENCIA = "TRANSFERENCIA", "Transferencia"

    # null=True para que dos compras recién creadas no choquen por un folio vacío ("")
    folio = models.CharField(max_length=20, unique=True, null=True, blank=True, editable=False)
    cita = models.OneToOneField(Cita, on_delete=models.PROTECT, related_name="compra")
    cliente = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="ventas_a_la_tienda")
    medio_pago = models.CharField(max_length=13, choices=MedioPago.choices)
    total = models.PositiveIntegerField(default=0, help_text="Total pagado al cliente")
    registrada_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="compras_registradas"
    )
    observacion = models.CharField(max_length=500, blank=True)
    fecha = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-fecha"]

    def __str__(self):
        return f"{self.folio} - ${self.total}"

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        # El folio se arma con el id, que la base de datos nunca repite
        if not self.folio:
            self.folio = f"C-{self.pk:06d}"
            Compra.objects.filter(pk=self.pk).update(folio=self.folio)


class DetalleCompra(models.Model):
    """Una carta comprada: en qué estado entró al inventario y cuánto se pagó (costo de compra)."""

    compra = models.ForeignKey(Compra, on_delete=models.CASCADE, related_name="detalles")
    carta_buscada = models.ForeignKey(CartaBuscada, on_delete=models.PROTECT, related_name="detalles_compra")
    stock_carta = models.ForeignKey(StockCarta, on_delete=models.PROTECT, related_name="compras_a_clientes")
    cantidad = models.PositiveIntegerField()
    precio_unitario = models.PositiveIntegerField(help_text="Lo que pagó la tienda por unidad (costo de compra)")

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(cantidad__gte=1), name="detallecompra_cantidad_positiva"),
            models.CheckConstraint(condition=Q(precio_unitario__gte=1), name="detallecompra_precio_positivo"),
        ]

    def __str__(self):
        return f"{self.cantidad} × {self.stock_carta}"

    @property
    def subtotal(self):
        return self.cantidad * self.precio_unitario
