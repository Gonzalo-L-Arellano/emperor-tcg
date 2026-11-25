"""
Carrito del POS guardado en la sesión del vendedor.

Formato en la sesión: {"producto-5": 2, "carta-7": 1}
(clave = tipo-id del ítem, valor = cantidad).
"""

from inventario.models import Producto, StockCarta, productos_de_tienda

CLAVE_SESION = "carrito_pos"
TIPOS = {"producto": Producto, "carta": StockCarta}


def clave_de(item):
    tipo = "producto" if isinstance(item, Producto) else "carta"
    return f"{tipo}-{item.pk}"


def obtener_item(tipo, pk):
    """Devuelve el Producto o StockCarta vendible, o None si no existe o no está activo."""
    if tipo == "producto":
        return productos_de_tienda().filter(pk=pk, activo=True).first()
    if tipo == "carta":
        return StockCarta.objects.select_related("carta").filter(pk=pk, carta__activo=True, carta__en_venta=True).first()
    return None


def leer(request):
    return request.session.get(CLAVE_SESION, {})


def guardar(request, carrito):
    request.session[CLAVE_SESION] = carrito


def vaciar(request):
    request.session.pop(CLAVE_SESION, None)


def lineas(request):
    """Lista de (item, cantidad) del carrito, ignorando ítems que ya no existen."""
    resultado = []
    for clave, cantidad in leer(request).items():
        tipo, _, pk = clave.partition("-")
        item = obtener_item(tipo, pk)
        if item is not None:
            resultado.append((item, cantidad))
    return resultado
