"""Filtro para mostrar precios en pesos chilenos: {% load precios %} {{ producto.precio|pesos }} → $12.990"""

from django import template

register = template.Library()


@register.filter
def pesos(valor):
    if valor in (None, ""):
        return ""
    return "$" + f"{int(valor):,}".replace(",", ".")
