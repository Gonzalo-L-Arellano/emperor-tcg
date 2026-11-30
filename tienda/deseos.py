"""
Lista de deseos: el cliente marca cartas y recibe un correo cuando hay stock.

- Un solo aviso cada vez que la carta pasa de agotada a tener stock (no en cada entrada).
- Se revisa solo: tienda/signals.py llama a revisar_deseos cada vez que cambia el stock de una carta,
  sin importar desde dónde (venta, compra a cliente, importación Excel, ajuste...).
"""

from django.db.models import Exists, OuterRef
from django.urls import reverse
from django.utils import timezone

from config.correos import enviar_correo_al_confirmar, url_absoluta
from inventario.models import StockCarta

from .models import Deseo


def tiene_stock(carta):
    return carta.vendible and StockCarta.objects.filter(carta=carta, stock__gt=0).exists()


def agregar_deseo(cliente, carta):
    """Agrega la carta a la lista. Si hoy tiene stock, no hay nada que esperar (se avisará si se agota y vuelve)."""
    deseo, _ = Deseo.objects.get_or_create(cliente=cliente, carta=carta, defaults={"esperando_stock": not tiene_stock(carta)})
    return deseo


def quitar_deseo(cliente, carta):
    Deseo.objects.filter(cliente=cliente, carta=carta).delete()


def revisar_deseos(carta):
    """Llamar cuando cambia el stock de la carta: avisa a quienes esperaban o deja a todos esperando si se agotó."""
    if not tiene_stock(carta):
        Deseo.objects.filter(carta=carta, esperando_stock=False).update(esperando_stock=True)
        return

    enlace = url_absoluta(reverse("tienda:detalle_carta", args=[carta.pk]))
    # Solo a quienes confirmaron su correo; los demás siguen esperando el próximo aviso
    por_avisar = list(
        Deseo.objects.filter(carta=carta, esperando_stock=True, cliente__email_verificado=True).select_related("cliente")
    )
    for deseo in por_avisar:
        if deseo.cliente.email and deseo.cliente.is_active:
            enviar_correo_al_confirmar(
                deseo.cliente.email, f"Llegó {carta.nombre} ({carta.codigo})", "deseo_disponible",
                {"deseo": deseo, "carta": carta, "enlace": enlace, "mis_deseos": url_absoluta(reverse("tienda:mis_deseos"))},
            )
    Deseo.objects.filter(pk__in=[deseo.pk for deseo in por_avisar]).update(
        esperando_stock=False, fecha_aviso=timezone.now()
    )


def deseos_con_disponibilidad(cliente):
    """Deseos del cliente con `disponible` (True si hoy se puede comprar)."""
    con_stock = StockCarta.objects.filter(carta=OuterRef("carta"), stock__gt=0, carta__activo=True, carta__en_venta=True)
    return Deseo.objects.filter(cliente=cliente).select_related("carta", "carta__expansion").annotate(
        disponible=Exists(con_stock)
    )
