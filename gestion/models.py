"""
Solicitudes de corrección: el vendedor no corrige directamente ciertos datos, pide la corrección con un
motivo y el administrador la aprueba o rechaza (gestion/solicitudes.py). Queda registro de quién pidió,
quién resolvió, cuándo y por qué.
"""

from django.conf import settings
from django.db import models
from django.db.models import Q


class Solicitud(models.Model):
    class Tipo(models.TextChoices):
        DATOS = "DATOS", "Cambio de nombre o apellidos"
        ANULAR_VENTA = "ANULAR_VENTA", "Anular una venta"
        CORREGIR_MOVIMIENTO = "CORREGIR_MOVIMIENTO", "Corregir un movimiento de stock"

    class Estado(models.TextChoices):
        PENDIENTE = "PENDIENTE", "Pendiente"
        APROBADA = "APROBADA", "Aprobada"
        RECHAZADA = "RECHAZADA", "Rechazada"

    tipo = models.CharField(max_length=20, choices=Tipo.choices)
    estado = models.CharField(max_length=10, choices=Estado.choices, default=Estado.PENDIENTE)
    solicitante = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="solicitudes")
    motivo = models.CharField(max_length=255)
    fecha = models.DateTimeField(auto_now_add=True)

    # Cambio de datos: los valores propuestos
    nombre = models.CharField(max_length=150, blank=True)
    apellido_paterno = models.CharField(max_length=150, blank=True)
    apellido_materno = models.CharField(max_length=150, blank=True)
    # Anulación de venta
    venta = models.ForeignKey("ventas.Venta", on_delete=models.PROTECT, null=True, blank=True, related_name="solicitudes")
    # Corrección de movimiento: la cantidad que debió registrarse y el movimiento que la corrige al aprobar
    movimiento = models.ForeignKey(
        "inventario.MovimientoStock", on_delete=models.PROTECT, null=True, blank=True, related_name="solicitudes"
    )
    cantidad_correcta = models.PositiveIntegerField(null=True, blank=True)
    movimiento_correccion = models.ForeignKey(
        "inventario.MovimientoStock", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )

    # Resolución del administrador
    revisada_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="solicitudes_revisadas"
    )
    fecha_revision = models.DateTimeField(null=True, blank=True)
    comentario = models.CharField(max_length=255, blank=True)

    class Meta:
        verbose_name = "Solicitud de corrección"
        verbose_name_plural = "Solicitudes de corrección"
        ordering = ["-fecha"]
        constraints = [
            # Una sola solicitud pendiente por venta, por movimiento y por cambio de datos de cada vendedor
            models.UniqueConstraint(
                fields=["venta"], condition=Q(estado="PENDIENTE", venta__isnull=False),
                name="solicitud_venta_pendiente_unica",
            ),
            models.UniqueConstraint(
                fields=["movimiento"], condition=Q(estado="PENDIENTE", movimiento__isnull=False),
                name="solicitud_movimiento_pendiente_unica",
            ),
            models.UniqueConstraint(
                fields=["solicitante"], condition=Q(estado="PENDIENTE", tipo="DATOS"),
                name="solicitud_datos_pendiente_unica",
            ),
        ]

    def __str__(self):
        return f"{self.folio} · {self.get_tipo_display()} · {self.get_estado_display()}"

    @property
    def folio(self):
        return f"S-{self.pk:05d}" if self.pk else ""

    @property
    def pendiente(self):
        return self.estado == self.Estado.PENDIENTE

    @property
    def detalle(self):
        """Qué se pide, en una línea (para las listas)."""
        if self.tipo == self.Tipo.DATOS:
            return f"Nombre: {self.nombre} {self.apellido_paterno} {self.apellido_materno}"
        if self.tipo == self.Tipo.ANULAR_VENTA:
            return f"Venta {self.venta.folio}"
        cantidad = abs(self.movimiento.cantidad)
        return (f"{self.movimiento.get_tipo_display()} de {cantidad} → {self.cantidad_correcta} "
                f"en {self.movimiento.item}")
