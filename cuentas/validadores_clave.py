"""
Reglas de las contraseñas (AUTH_PASSWORD_VALIDATORS en config/settings.py), con mensajes propios.

Son las mismas que muestra la lista de requisitos del navegador (static/js/validaciones.js):
al menos 8 caracteres, con letras y números, distinta de tus datos y que no sea una contraseña común.
"""

import re

from django.contrib.auth.password_validation import CommonPasswordValidator, UserAttributeSimilarityValidator
from django.core.exceptions import ValidationError

LARGO_MINIMO = 8


class LargoMinimoClave:
    def validate(self, password, user=None):
        if len(password) < LARGO_MINIMO:
            raise ValidationError(f"La contraseña debe tener al menos {LARGO_MINIMO} caracteres.", code="clave_corta")

    def get_help_text(self):
        return f"Al menos {LARGO_MINIMO} caracteres."


class LetrasYNumerosClave:
    def validate(self, password, user=None):
        if not re.search(r"[A-Za-zÁÉÍÓÚÜÑáéíóúüñ]", password) or not re.search(r"[0-9]", password):
            raise ValidationError("La contraseña debe tener al menos una letra y un número.", code="clave_sin_mezcla")

    def get_help_text(self):
        return "Al menos una letra y un número."


class DistintaDeTusDatosClave(UserAttributeSimilarityValidator):
    """No puede contener tu usuario, nombre, apellidos ni la parte del correo antes de la @ (desde 4 letras),
    ni parecerse demasiado a ellos (la medida de parecido es la de Django)."""

    DEFAULT_USER_ATTRIBUTES = ("username", "first_name", "last_name", "apellido_materno", "email")
    MENSAJE = "La contraseña se parece demasiado a tu usuario, nombre o correo."

    def validate(self, password, user=None):
        if user is not None:
            clave = password.lower()
            for atributo in self.user_attributes:
                dato = str(getattr(user, atributo, "") or "").lower().split("@")[0].strip()
                if len(dato) >= 4 and dato in clave:
                    raise ValidationError(self.MENSAJE, code="clave_parecida")
        try:
            super().validate(password, user)
        except ValidationError:
            raise ValidationError(self.MENSAJE, code="clave_parecida")

    def get_help_text(self):
        return "Distinta de tu usuario, nombre y correo."


class NoComunClave(CommonPasswordValidator):
    """Rechaza las ~20.000 contraseñas más usadas (lista que trae Django)."""

    def validate(self, password, user=None):
        try:
            super().validate(password, user)
        except ValidationError:
            raise ValidationError("Esa contraseña es muy común y fácil de adivinar. Elige otra.", code="clave_comun")

    def get_help_text(self):
        return "Que no sea una contraseña común."
