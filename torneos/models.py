"""
Torneos de Emperor TCG.

Cada torneo tiene un Producto interno de inscripción: su precio es el valor de la
inscripción y su stock son los cupos disponibles. Así la inscripción se cobra como
una Venta normal (comprobante, IVA, cierre de caja) y nunca se venden más cupos de
los que hay. La lógica está en torneos/servicios.py.
"""

from django.conf import settings
from django.db import models
from django.db.models import Q

from inventario.models import Producto
from ventas.models import Venta


class Torneo(models.Model):
    class Estado(models.TextChoices):
        ABIERTO = "ABIERTO", "Inscripciones abiertas"
        CERRADO = "CERRADO", "Inscripciones cerradas"
        FINALIZADO = "FINALIZADO", "Finalizado"
        SUSPENDIDO = "SUSPENDIDO", "Suspendido"

    nombre = models.CharField(max_length=150)
    descripcion = models.TextField(blank=True)
    fecha_hora = models.DateTimeField()
    formato = models.CharField(max_length=100, blank=True, help_text="Ej: Estándar, Sellado")
    cupos = models.PositiveIntegerField()
    producto_inscripcion = models.OneToOneField(
        Producto, on_delete=models.PROTECT, related_name="torneo", editable=False
    )
    premio_producto = models.ForeignKey(
        Producto, on_delete=models.PROTECT, related_name="torneos_premio", null=True, blank=True,
        help_text="Producto que se entrega como premio (ej. sobre GD01)",
    )
    sobres_por_jugador = models.PositiveIntegerField(default=0, help_text="Unidades de premio por cada inscrito")
    premios_apartados = models.PositiveIntegerField(default=0, editable=False)
    estado = models.CharField(max_length=10, choices=Estado.choices, default=Estado.ABIERTO)
    motivo_suspension = models.CharField(max_length=255, blank=True)
    recordatorio_enviado = models.BooleanField(
        default=False, editable=False, help_text="Ya se envió el correo del día antes (enviar_recordatorios)"
    )
    creado_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    fecha_creacion = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Torneo"
        verbose_name_plural = "Torneos"
        ordering = ["-fecha_hora"]
        constraints = [
            models.CheckConstraint(condition=Q(cupos__gt=0), name="torneo_cupos_positivos"),
        ]

    def __str__(self):
        return f"{self.nombre} ({self.fecha_hora:%d/%m/%Y})"

    @property
    def codigo(self):
        """Referencia para los movimientos de stock de premios. Ej: T-0001."""
        return f"T-{self.pk:04d}"

    @property
    def precio_inscripcion(self):
        return self.producto_inscripcion.precio

    @property
    def cupos_disponibles(self):
        return self.producto_inscripcion.stock

    @property
    def cupos_ocupados(self):
        return self.cupos - self.cupos_disponibles

    def inscripciones_pagadas(self):
        return self.inscripciones.filter(venta__estado=Venta.Estado.PAGADA).select_related("jugador", "venta")


class RepartoPremio(models.Model):
    """Porcentaje del pozo de premios para una posición. Los de un torneo suman 100."""

    torneo = models.ForeignKey(Torneo, on_delete=models.CASCADE, related_name="reparto")
    posicion = models.PositiveSmallIntegerField()
    porcentaje = models.PositiveSmallIntegerField()

    class Meta:
        verbose_name = "Reparto de premio"
        verbose_name_plural = "Reparto de premios"
        ordering = ["posicion"]
        constraints = [
            models.UniqueConstraint(fields=["torneo", "posicion"], name="reparto_posicion_unica"),
            models.CheckConstraint(condition=Q(posicion__gt=0), name="reparto_posicion_positiva"),
            models.CheckConstraint(
                condition=Q(porcentaje__gt=0, porcentaje__lte=100), name="reparto_porcentaje_valido"
            ),
        ]

    def __str__(self):
        return f"{self.posicion}° - {self.porcentaje}%"


class Inscripcion(models.Model):
    """Un jugador en un torneo. Está vigente mientras su venta esté pagada."""

    torneo = models.ForeignKey(Torneo, on_delete=models.PROTECT, related_name="inscripciones")
    jugador = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="inscripciones"
    )
    nombre_jugador = models.CharField(max_length=150, blank=True, help_text="Para jugadores sin cuenta")
    id_bandai = models.CharField(max_length=30, blank=True, help_text="ID de jugador de Bandai (opcional)")
    venta = models.OneToOneField(Venta, on_delete=models.PROTECT, related_name="inscripcion")
    posicion = models.PositiveSmallIntegerField(null=True, blank=True)
    premio_sobres = models.PositiveIntegerField(default=0)
    fecha = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Inscripción"
        verbose_name_plural = "Inscripciones"
        ordering = ["posicion", "fecha"]
        constraints = [
            models.CheckConstraint(
                condition=Q(jugador__isnull=False) | ~Q(nombre_jugador=""), name="inscripcion_con_jugador"
            ),
        ]

    def __str__(self):
        return f"{self.nombre} - {self.torneo}"

    @property
    def nombre(self):
        if self.jugador:
            return self.jugador.get_full_name() or self.jugador.username
        return self.nombre_jugador


def torneos_inscritos(usuario):
    """Ids de los torneos donde `usuario` tiene una inscripción vigente (pagada). Vacío si no inició sesión."""
    if not usuario.is_authenticated:
        return set()
    return set(
        Inscripcion.objects.filter(jugador=usuario, venta__estado=Venta.Estado.PAGADA).values_list("torneo_id", flat=True)
    )
