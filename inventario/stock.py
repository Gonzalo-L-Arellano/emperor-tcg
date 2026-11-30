"""
ÚNICO lugar donde se modifica el stock (y el precio de las cartas).

Ventas, tienda, compras y torneos deben usar estas funciones; nadie cambia
`stock` ni `precio` directamente. Cada función:
- trabaja dentro de transaction.atomic(): o se guarda todo, o nada;
- bloquea la fila con select_for_update(): dos ventas simultáneas no pueden
  descontar el mismo stock;
- deja registro (MovimientoStock o HistorialPrecio).

Costo promedio ponderado: cuando entran unidades con costo conocido (recepción de proveedor,
compra a cliente, entrada con costo), el costo promedio del producto o carta se recalcula:

    nuevo promedio = (stock anterior × promedio anterior + cantidad × costo) / stock nuevo

Si antes no había costo registrado (promedio 0), el nuevo promedio es el costo de la entrada.
Las salidas no cambian el promedio y guardan en el movimiento el costo con que salieron (kardex).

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

TIPOS_ENTRADA = {Tipo.ENTRADA, Tipo.ANULACION, Tipo.COMPRA_CLIENTE, Tipo.RECEPCION}
TIPOS_SALIDA = {Tipo.SALIDA, Tipo.VENTA, Tipo.APERTURA, Tipo.PREMIO_TORNEO}


class StockInsuficiente(Exception):
    """Se intentó sacar más unidades de las que hay."""


def _bloquear(item):
    """Vuelve a leer el producto o stock de carta bloqueando su fila hasta el fin de la transacción."""
    if not isinstance(item, (Producto, StockCarta)):
        raise TypeError("Solo se puede mover stock de un Producto o de un StockCarta.")
    return type(item).objects.select_for_update().get(pk=item.pk)


def costo_promedio_nuevo(stock_anterior, promedio_anterior, cantidad, costo):
    """Promedio ponderado al entrar `cantidad` unidades a `costo` cada una (pesos enteros)."""
    if promedio_anterior == 0 or stock_anterior == 0:
        return costo
    return round((stock_anterior * promedio_anterior + cantidad * costo) / (stock_anterior + cantidad))


def _guardar_movimiento(item, bloqueado, tipo, stock_nuevo, usuario, motivo, referencia, costo_unitario=None, causa=""):
    stock_anterior = bloqueado.stock
    campos = ["stock"]
    if costo_unitario is not None and stock_nuevo > stock_anterior:
        bloqueado.costo_promedio = costo_promedio_nuevo(
            stock_anterior, bloqueado.costo_promedio, stock_nuevo - stock_anterior, costo_unitario
        )
        campos.append("costo_promedio")
    elif costo_unitario is None:
        costo_unitario = bloqueado.costo_promedio or None  # sale (o entra) al costo promedio vigente
    bloqueado.stock = stock_nuevo
    bloqueado.save(update_fields=campos)
    item.stock = stock_nuevo  # el objeto que recibió la función también queda actualizado
    item.costo_promedio = bloqueado.costo_promedio

    return MovimientoStock.objects.create(
        producto=bloqueado if isinstance(bloqueado, Producto) else None,
        stock_carta=bloqueado if isinstance(bloqueado, StockCarta) else None,
        tipo=tipo,
        cantidad=stock_nuevo - stock_anterior,
        stock_anterior=stock_anterior,
        stock_nuevo=stock_nuevo,
        motivo=motivo,
        causa=causa,
        costo_unitario=costo_unitario,
        referencia=referencia,
        usuario=usuario,
    )


@transaction.atomic
def registrar_movimiento(item, tipo, cantidad, usuario, motivo="", referencia="", costo_unitario=None, causa=""):
    """Suma o resta `cantidad` unidades según el tipo. Devuelve el MovimientoStock creado.

    - `item`: un Producto o un StockCarta.
    - `cantidad`: siempre positiva; el tipo define si entra o sale.
    - `costo_unitario`: solo en entradas, el costo de compra por unidad (recalcula el costo promedio).
    - `causa`: en las SALIDA manuales, una de MovimientoStock.Causa (merma, pérdida...).
    - Lanza StockInsuficiente si es una salida mayor al stock disponible.
    """
    if cantidad <= 0:
        raise ValueError("La cantidad debe ser mayor a 0.")
    if costo_unitario is not None and (tipo not in TIPOS_ENTRADA or costo_unitario < 0):
        raise ValueError("El costo solo se indica en entradas y no puede ser negativo.")

    bloqueado = _bloquear(item)

    if tipo in TIPOS_ENTRADA:
        stock_nuevo = bloqueado.stock + cantidad
    elif tipo in TIPOS_SALIDA:
        if cantidad > bloqueado.stock:
            raise StockInsuficiente(f"Stock insuficiente: hay {bloqueado.stock} y se pidieron {cantidad}.")
        stock_nuevo = bloqueado.stock - cantidad
    else:
        raise ValueError(f"Tipo de movimiento no válido aquí: {tipo}. Para ajustes use ajustar_stock().")

    return _guardar_movimiento(item, bloqueado, tipo, stock_nuevo, usuario, motivo, referencia, costo_unitario, causa)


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
    """Cambia el precio de una carta en un estado y lo deja en el historial.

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
