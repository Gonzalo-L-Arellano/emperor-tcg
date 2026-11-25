"""
Validaciones comunes de los formularios (un solo lugar para las reglas y sus mensajes).
"""

import re

from django import forms
from django.utils import timezone

# Topes razonables: evitan números absurdos (y errores de la base de datos con números gigantes)
PRECIO_MAXIMO = 10_000_000  # precios, valores de inscripción y pagos por carta
CANTIDAD_MAXIMA = 9_999  # unidades por movimiento, línea o stock inicial
MONTO_CAJA_MAXIMO = 100_000_000  # efectivo contado en la caja


def normalizar_celular(valor):
    """Celular chileno: 9 dígitos que empiezan con 9. Acepta «912345678», «9 1234 5678»,
    «+56 9 1234 5678» o «56912345678» y lo deja siempre como «+56912345678».
    Vacío se permite (el teléfono es opcional)."""
    valor = (valor or "").strip()
    if not valor:
        return ""
    digitos = re.sub(r"[\s\-().]", "", valor)
    if digitos.startswith("+"):
        digitos = digitos[1:]
    if digitos.startswith("56") and len(digitos) == 11:
        digitos = digitos[2:]
    if not (digitos.isdigit() and len(digitos) == 9 and digitos.startswith("9")):
        raise forms.ValidationError("Escribe un celular chileno de 9 dígitos que empiece con 9 (ej: 9 1234 5678).")
    return f"+56{digitos}"


NOMBRE_VALIDO = re.compile(r"^[A-Za-zÁÉÍÓÚÜÑáéíóúüñ]+(?:[ '\-][A-Za-zÁÉÍÓÚÜÑáéíóúüñ]+)*$")


def validar_nombre_persona(valor, campo="El nombre"):
    """Solo letras (con tildes y ñ), separadas por espacios, guion o apóstrofo. Vacío se permite."""
    valor = " ".join((valor or "").split())  # quita espacios dobles
    if valor and not NOMBRE_VALIDO.match(valor):
        raise forms.ValidationError(f"{campo} solo puede tener letras, espacios, guion o apóstrofo.")
    return valor


def validar_fecha_futura(valor, mensaje="La fecha debe ser futura."):
    if valor is not None and valor <= timezone.now():
        raise forms.ValidationError(mensaje)
    return valor
