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


# Países para el prefijo del teléfono (Chile primero). Código de país sin el «+».
PAISES_TELEFONO = [
    ("56", "Chile +56"), ("54", "Argentina +54"), ("591", "Bolivia +591"), ("55", "Brasil +55"),
    ("57", "Colombia +57"), ("593", "Ecuador +593"), ("34", "España +34"), ("1", "Estados Unidos +1"),
    ("52", "México +52"), ("595", "Paraguay +595"), ("51", "Perú +51"), ("598", "Uruguay +598"),
    ("58", "Venezuela +58"),
]
CODIGOS_TELEFONO = {codigo for codigo, _ in PAISES_TELEFONO}


def normalizar_telefono_pais(codigo, numero, solo_celular=True):
    """Teléfono con el prefijo del país aparte (el campo muestra el «+56» fuera del número).

    - Chile (56): las reglas chilenas de siempre (celular de 9 dígitos que empieza con 9; con
      `solo_celular=False` también fijos, ej. proveedores).
    - Otro país: de 6 a 12 dígitos.
    Devuelve «+<código><número>» (ej. «+56912345678», «+5491123456789») o "" si viene vacío.
    """
    numero = re.sub(r"[\s\-().]", "", numero or "")
    if not numero:
        return ""
    codigo = codigo if codigo in CODIGOS_TELEFONO else "56"
    if numero.startswith("+"):
        # Pegaron el número completo con su prefijo: si es de un país de la lista, se respeta
        for posible in sorted(CODIGOS_TELEFONO, key=len, reverse=True):
            if numero[1:].startswith(posible):
                codigo, numero = posible, numero[1 + len(posible):]
                break
    if codigo == "56":
        return normalizar_celular(numero) if solo_celular else normalizar_telefono(numero)
    if not (numero.isdigit() and 6 <= len(numero) <= 12):
        raise forms.ValidationError("Escribe el número sin el prefijo del país: entre 6 y 12 dígitos.")
    if len(codigo) + len(numero) > 14:
        raise forms.ValidationError("El número es demasiado largo.")
    return f"+{codigo}{numero}"


def separar_telefono(valor):
    """«+5491123456789» → («54», «91123456789»). Sin prefijo conocido, se asume Chile."""
    valor = (valor or "").strip()
    if valor.startswith("+"):
        for codigo in sorted(CODIGOS_TELEFONO, key=len, reverse=True):
            if valor[1:].startswith(codigo):
                return codigo, valor[1 + len(codigo):]
    return "56", valor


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


# --- Textos, códigos y teléfonos (auditoría de validaciones del 30-11) ---

TEXTO_LARGO_MAXIMO = 1000  # descripciones y notas
TIENE_LETRA_O_NUMERO = re.compile(r"[0-9A-Za-zÁÉÍÓÚÜÑáéíóúüñ]")


def validar_texto(valor, campo="Este campo", minimo=2):
    """Texto libre (nombres de productos, motivos…): quita espacios sobrantes y exige al menos `minimo`
    caracteres y una letra o número, así no se aceptan «.», «---» ni solo espacios. Vacío se permite
    (la obligatoriedad la define el campo)."""
    valor = " ".join((valor or "").split())
    if not valor:
        return ""
    if len(valor) < minimo or not TIENE_LETRA_O_NUMERO.search(valor):
        raise forms.ValidationError(f"{campo} debe tener al menos {minimo} caracteres, con letras o números.")
    return valor


CODIGO_CARTA = re.compile(r"^[A-Z]{1,4}[0-9]{0,3}-[0-9]{3}[A-Z]?$")
CODIGO_EXPANSION = re.compile(r"^[A-Z]{1,4}[0-9]{1,3}[A-Z]?$")


def validar_codigo_carta(valor):
    """Código impreso en la carta: expansión, guion y número de 3 dígitos (GD01-001, ST01-012)."""
    valor = (valor or "").strip().upper().replace(" ", "")
    if not CODIGO_CARTA.match(valor):
        raise forms.ValidationError("Escribe el código como aparece en la carta, por ejemplo GD01-001.")
    return valor


def validar_codigo_expansion(valor):
    """Código de expansión: letras y números, sin espacios (GD01, ST01)."""
    valor = (valor or "").strip().upper().replace(" ", "")
    if not CODIGO_EXPANSION.match(valor):
        raise forms.ValidationError("Escribe el código de la expansión, por ejemplo GD01 o ST01.")
    return valor


def normalizar_telefono(valor):
    """Teléfono chileno fijo o celular: 9 dígitos (fijos de Santiago empiezan con 2, celulares con 9).
    Acepta espacios, guiones y el +56; lo guarda como «+56XXXXXXXXX». Vacío se permite."""
    valor = (valor or "").strip()
    if not valor:
        return ""
    digitos = re.sub(r"[\s\-().]", "", valor).removeprefix("+")
    if digitos.startswith("56") and len(digitos) == 11:
        digitos = digitos[2:]
    if not (digitos.isdigit() and len(digitos) == 9 and digitos[0] in "23456789"):
        raise forms.ValidationError("Escribe un teléfono chileno de 9 dígitos (ej: 2 2345 6789 o 9 1234 5678).")
    return f"+56{digitos}"


DOCUMENTO_VALIDO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 .\-/#]*$")


def validar_documento(valor):
    """N° de factura o guía: letras, números y . - / #, con al menos un número."""
    valor = " ".join((valor or "").split())
    if not DOCUMENTO_VALIDO.match(valor) or not re.search(r"[0-9]", valor):
        raise forms.ValidationError("Escribe el número del documento (letras, números, guion o barra), ej: F-12345.")
    return valor


def validar_id_bandai(valor):
    """ID de jugador de Bandai: solo letras, números y guion (el formato exacto lo confirma el dueño)."""
    valor = (valor or "").strip()
    if valor and not re.fullmatch(r"[A-Za-z0-9\-]{4,30}", valor):
        raise forms.ValidationError("El ID de Bandai solo puede tener letras, números y guion (4 a 30 caracteres).")
    return valor


def validar_fecha_lanzamiento(fecha):
    """Fechas de lanzamiento razonables: desde 2020 y hasta 2 años hacia adelante (preventas anunciadas)."""
    if fecha is None:
        return None
    hoy = timezone.localdate()
    if fecha.year < 2020 or fecha > hoy.replace(year=hoy.year + 2):
        raise forms.ValidationError("La fecha de lanzamiento debe estar entre 2020 y dos años más desde hoy.")
    return fecha
