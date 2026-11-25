"""Carrito web del cliente, guardado en la base de datos (modelo ItemCarrito).

Las vistas solo usan estas funciones. El stock no se aparta: se revisa aquí al agregar
y la venta lo vuelve a revisar al pagar (ventas.servicios).
"""

from django.db.models import Sum

from inventario.models import Producto, StockCarta, productos_de_tienda
from ventas.servicios import calcular_iva, describir

from .models import ItemCarrito


class CarritoError(Exception):
    """Algo que el cliente puede corregir, por ejemplo pedir más unidades de las que hay."""


def productos_vendibles():
    """Producto sellado que se puede agregar (sin los productos internos de torneos)."""
    return productos_de_tienda().filter(activo=True)


def cartas_vendibles():
    """Estados de carta que se pueden agregar (cartas activas y con la venta no pausada)."""
    return StockCarta.objects.select_related("carta").filter(carta__activo=True, carta__en_venta=True)


def items_del_cliente(cliente):
    return ItemCarrito.objects.filter(cliente=cliente).select_related("producto", "stock_carta__carta")


def _validar_cantidad(item, cantidad):
    if item.stock == 0:
        raise CarritoError(f"{describir(item)} no tiene stock.")
    if cantidad > item.stock:
        raise CarritoError(f"Solo quedan {item.stock} unidades de {describir(item)}.")


def agregar(cliente, item, cantidad):
    """Agrega un Producto o StockCarta. Si ya estaba en el carrito, suma la cantidad."""
    campo = "producto" if isinstance(item, Producto) else "stock_carta"
    linea = ItemCarrito.objects.filter(cliente=cliente, **{campo: item}).first()
    en_carrito = linea.cantidad if linea else 0
    _validar_cantidad(item, en_carrito + cantidad)

    if linea:
        linea.cantidad += cantidad
        linea.save(update_fields=["cantidad"])
        return linea
    return ItemCarrito.objects.create(cliente=cliente, cantidad=cantidad, **{campo: item})


def cambiar_cantidad(linea, cantidad):
    """Deja la línea con esa cantidad; con 0 se quita del carrito."""
    if cantidad == 0:
        linea.delete()
        return None
    _validar_cantidad(linea.item, cantidad)
    linea.cantidad = cantidad
    linea.save(update_fields=["cantidad"])
    return linea


def vaciar(cliente):
    ItemCarrito.objects.filter(cliente=cliente).delete()


def cantidad_de_unidades(cliente):
    return ItemCarrito.objects.filter(cliente=cliente).aggregate(total=Sum("cantidad"))["total"] or 0


def resumen(cliente):
    """Líneas del carrito con total, neto e IVA (precios actuales, IVA incluido)."""
    lineas = list(items_del_cliente(cliente))
    total = sum(linea.subtotal for linea in lineas)
    neto, iva = calcular_iva(total)
    return {
        "lineas": lineas,
        "total": total,
        "neto": neto,
        "iva": iva,
        "falta_stock": any(linea.falta_stock for linea in lineas),
    }


def lineas_para_venta(cliente):
    """Formato que espera ventas.servicios.crear_venta_pendiente: [(item, cantidad), ...]."""
    return [(linea.item, linea.cantidad) for linea in items_del_cliente(cliente)]
