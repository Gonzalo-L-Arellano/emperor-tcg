from django.conf import settings
from django.db import models
from django.db.models import Q

from inventario.models import Producto, StockCarta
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
        """Lo que se puede comprar hoy (0 si el producto o la carta se dieron de baja)."""
        activo = self.producto.activo if self.producto else self.stock_carta.carta.activo
        return self.item.stock if activo else 0

    @property
    def falta_stock(self):
        return self.cantidad > self.stock_disponible
