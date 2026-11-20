from .carrito import cantidad_de_unidades


def carrito(request):
    """Unidades en el carrito para mostrar «Carrito (n)» en el encabezado."""
    if not request.user.is_authenticated:
        return {}
    return {"cantidad_carrito": cantidad_de_unidades(request.user)}
