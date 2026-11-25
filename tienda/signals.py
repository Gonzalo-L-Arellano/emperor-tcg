"""Revisa la lista de deseos cada vez que cambia el stock de una carta (ver tienda/deseos.py)."""

from django.db.models.signals import post_save
from django.dispatch import receiver

from inventario.models import Carta, StockCarta

from .deseos import revisar_deseos


@receiver(post_save, sender=StockCarta)
def stock_carta_guardado(sender, instance, update_fields=None, **kwargs):
    # stock.py guarda con update_fields=["stock"]; un cambio de precio no toca la lista de deseos
    if update_fields is not None and "stock" not in update_fields:
        return
    revisar_deseos(instance.carta)


@receiver(post_save, sender=Carta)
def carta_guardada(sender, instance, update_fields=None, **kwargs):
    # Al pausar o reanudar la venta: pausada = espera; reanudada con stock = aviso
    if update_fields is not None and "en_venta" in update_fields:
        revisar_deseos(instance)
