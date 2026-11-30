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


def normalizar_rut(valor):
    """RUT chileno con dígito verificador (módulo 11). Acepta «76.123.456-0», «761234560» o «76123456-0»
    y lo devuelve como «76.123.456-0». Lanza ValidationError si el dígito no corresponde."""
    limpio = re.sub(r"[.\s-]", "", (valor or "").strip()).upper()
    if not re.fullmatch(r"\d{7,8}[0-9K]", limpio):
        raise forms.ValidationError("Escribe un RUT válido, por ejemplo 76.123.456-0.")
    cuerpo, dv = limpio[:-1], limpio[-1]
    suma, factor = 0, 2
    for digito in reversed(cuerpo):
        suma += int(digito) * factor
        factor = 2 if factor == 7 else factor + 1
    esperado = {11: "0", 10: "K"}.get(11 - suma % 11, str(11 - suma % 11))
    if dv != esperado:
        raise forms.ValidationError("El dígito verificador del RUT no corresponde.")
    return f"{int(cuerpo):,}".replace(",", ".") + f"-{dv}"


def validar_codigo_barras(valor):
    """EAN-8, UPC-A (12), EAN-13/JAN o GTIN-14: solo dígitos y con dígito de control correcto. Vacío se permite."""
    valor = (valor or "").strip().replace(" ", "")
    if not valor:
        return None
    if not valor.isdigit() or len(valor) not in (8, 12, 13, 14):
        raise forms.ValidationError("El código de barras debe tener 8, 12, 13 o 14 dígitos.")
    cuerpo, control = valor[:-1], int(valor[-1])
    suma = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(cuerpo)))
    if (10 - suma % 10) % 10 != control:
        raise forms.ValidationError("El código de barras no es válido (revisa que esté bien escrito).")
    return valor
