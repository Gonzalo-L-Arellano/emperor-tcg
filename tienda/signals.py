"""Revisa la lista de deseos cada vez que cambia el stock de una carta (ver tienda/deseos.py)."""

from django.db.models.signals import post_save
from django.dispatch import receiver

from inventario.models import Carta, Expansion, StockCarta

from .deseos import revisar_deseos


@receiver(post_save, sender=StockCarta)
def stock_carta_guardado(sender, instance, update_fields=None, **kwargs):
    # stock.py guarda con update_fields=["stock"]; un cambio de precio no toca la lista de deseos
    if update_fields is not None and "stock" not in update_fields:
        return
    revisar_deseos(instance.carta)


@receiver(post_save, sender=Carta)
def carta_guardada(sender, instance, update_fields=None, **kwargs):
    # Al pausar/reanudar la venta o dar de baja/reactivar: si no se vende, espera; si vuelve con stock, aviso
    if update_fields is not None and {"en_venta", "activo"} & set(update_fields):
        revisar_deseos(instance)


@receiver(post_save, sender=Expansion)
def expansion_guardada(sender, instance, update_fields=None, **kwargs):
    # Al reactivar una expansión desactivada, avisa a quienes esperan sus cartas si ya tienen stock
    if update_fields is not None and "activa" in update_fields and instance.activa:
        for carta in instance.cartas.filter(activo=True, en_venta=True, stocks__stock__gt=0).distinct():
            revisar_deseos(carta)
