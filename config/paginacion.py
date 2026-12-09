"""
Paginación común de todas las listas (panel y tienda).

    pagina = paginar(request, ventas)               # 25 por página si el usuario no eligió otro
    pagina = paginar(request, cartas, por_defecto=24, opciones=OPCIONES_GRILLA)

En la plantilla: {% include "_paginacion.html" %} (necesita `pagina` en el contexto). Muestra
«Mostrando 1–25 de 340», los números de página y la lista «Mostrar 10 / 25 / 50 / 100 por página».
El tamaño elegido viaja en la URL (?por_pagina=50): se conserva al cambiar de página y al filtrar.
"""

from django.core.paginator import Paginator

OPCIONES_TABLA = (10, 25, 50, 100)
OPCIONES_GRILLA = (12, 24, 48, 96)  # catálogos en grilla: múltiplos de 2, 3, 4 y 6 columnas


def por_pagina(request, por_defecto=25, opciones=OPCIONES_TABLA):
    """Cantidad por página pedida en la URL; si no es una de las opciones, la por defecto."""
    valor = request.GET.get("por_pagina", "")
    return int(valor) if valor.isdigit() and int(valor) in opciones else por_defecto


def paginar(request, lista, por_defecto=25, opciones=OPCIONES_TABLA):
    """Página pedida (?pagina=) de `lista`. Una página que no existe muestra la última, sin error."""
    pagina = Paginator(lista, por_pagina(request, por_defecto, opciones)).get_page(request.GET.get("pagina"))
    pagina.opciones_por_pagina = opciones
    pagina.numeros = list(pagina.paginator.get_elided_page_range(pagina.number, on_each_side=2, on_ends=1))
    return pagina
