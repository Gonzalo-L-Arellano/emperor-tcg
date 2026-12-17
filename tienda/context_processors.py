from .carrito import cantidad_de_unidades
from .deseos import deseos_con_disponibilidad


def carrito(request):
    """«Carrito (n)» y, para clientes, cuántas cartas de su lista de deseos ya tienen stock."""
    if not request.user.is_authenticated:
        return {}
    contexto = {"cantidad_carrito": cantidad_de_unidades(request.user)}
    if request.user.es_cliente:
        deseos = deseos_con_disponibilidad(request.user)
        contexto["deseos_disponibles"] = deseos.filter(disponible=True).count()
        # Para pintar el corazón lleno en las tarjetas del catálogo
        contexto["ids_deseos"] = set(deseos.values_list("carta_id", flat=True))
    return contexto
