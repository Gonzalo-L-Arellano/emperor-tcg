"""
ÚNICO lugar donde se modifica el stock (y el precio de las cartas).

Ventas, tienda, compras y torneos deben usar estas funciones; nadie cambia
`stock` ni `precio` directamente. Cada función:
- trabaja dentro de transaction.atomic(): o se guarda todo, o nada;
- bloquea la fila con select_for_update(): dos ventas simultáneas no pueden
  descontar el mismo stock;
- deja registro (MovimientoStock o HistorialPrecio).

Ejemplo (desde ventas):

    from inventario.stock import registrar_movimiento, StockInsuficiente

    try:
        registrar_movimiento(stock_carta, MovimientoStock.Tipo.VENTA, 2, request.user, referencia=venta.folio)
    except StockInsuficiente as error:
        ...  # avisar al usuario
"""

from django.db import transaction

from .models import HistorialPrecio, MovimientoStock, Producto, StockCarta

Tipo = MovimientoStock.Tipo

TIPOS_ENTRADA = {Tipo.ENTRADA, Tipo.ANULACION, Tipo.COMPRA_CLIENTE}
TIPOS_SALIDA = {Tipo.SALIDA, Tipo.VENTA, Tipo.APERTURA, Tipo.PREMIO_TORNEO}


class StockInsuficiente(Exception):
    """Se intentó sacar más unidades de las que hay."""


def _bloquear(item):
    """Vuelve a leer el producto o stock de carta bloqueando su fila hasta el fin de la transacción."""
    if not isinstance(item, (Producto, StockCarta)):
        raise TypeError("Solo se puede mover stock de un Producto o de un StockCarta.")
    return type(item).objects.select_for_update().get(pk=item.pk)


def _guardar_movimiento(item, bloqueado, tipo, stock_nuevo, usuario, motivo, referencia):
    stock_anterior = bloqueado.stock
    bloqueado.stock = stock_nuevo
    bloqueado.save(update_fields=["stock"])
    item.stock = stock_nuevo  # el objeto que recibió la función también queda actualizado

    return MovimientoStock.objects.create(
        producto=bloqueado if isinstance(bloqueado, Producto) else None,
        stock_carta=bloqueado if isinstance(bloqueado, StockCarta) else None,
        tipo=tipo,
        cantidad=stock_nuevo - stock_anterior,
        stock_anterior=stock_anterior,
        stock_nuevo=stock_nuevo,
        motivo=motivo,
        referencia=referencia,
        usuario=usuario,
    )


@transaction.atomic
def registrar_movimiento(item, tipo, cantidad, usuario, motivo="", referencia=""):
    """Suma o resta `cantidad` unidades según el tipo. Devuelve el MovimientoStock creado.

    - `item`: un Producto o un StockCarta.
    - `cantidad`: siempre positiva; el tipo define si entra o sale.
    - Lanza StockInsuficiente si es una salida mayor al stock disponible.
    """
    if cantidad <= 0:
        raise ValueError("La cantidad debe ser mayor a 0.")

    bloqueado = _bloquear(item)

    if tipo in TIPOS_ENTRADA:
        stock_nuevo = bloqueado.stock + cantidad
    elif tipo in TIPOS_SALIDA:
        if cantidad > bloqueado.stock:
            raise StockInsuficiente(f"Stock insuficiente: hay {bloqueado.stock} y se pidieron {cantidad}.")
        stock_nuevo = bloqueado.stock - cantidad
    else:
        raise ValueError(f"Tipo de movimiento no válido aquí: {tipo}. Para ajustes use ajustar_stock().")

    return _guardar_movimiento(item, bloqueado, tipo, stock_nuevo, usuario, motivo, referencia)


@transaction.atomic
def ajustar_stock(item, stock_real, usuario, motivo):
    """Deja el stock en `stock_real` (ej. después de contar el inventario físico).

    Devuelve el MovimientoStock creado, o None si el stock ya era ese.
    """
    if stock_real < 0:
        raise ValueError("El stock no puede ser negativo.")
    if not motivo:
        raise ValueError("Todo ajuste debe indicar el motivo.")

    bloqueado = _bloquear(item)
    if bloqueado.stock == stock_real:
        item.stock = stock_real
        return None

    return _guardar_movimiento(item, bloqueado, Tipo.AJUSTE, stock_real, usuario, motivo, "")


@transaction.atomic
def cambiar_precio(stock_carta, precio_nuevo, usuario):
    """Cambia el precio de una carta en un estado/idioma y lo deja en el historial.

    Devuelve el HistorialPrecio creado, o None si el precio no cambió.
    """
    if precio_nuevo <= 0:
        raise ValueError("El precio debe ser mayor a 0.")

    bloqueado = StockCarta.objects.select_for_update().get(pk=stock_carta.pk)
    precio_anterior = bloqueado.precio
    if precio_anterior == precio_nuevo:
        return None

    bloqueado.precio = precio_nuevo
    bloqueado.save(update_fields=["precio"])
    stock_carta.precio = precio_nuevo

    return HistorialPrecio.objects.create(
        stock_carta=bloqueado,
        precio_anterior=precio_anterior,
        precio_nuevo=precio_nuevo,
        usuario=usuario,
    )
