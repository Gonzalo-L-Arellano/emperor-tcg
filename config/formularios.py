"""
Base de todos los formularios del sitio: mensajes de error propios y reglas para validar en el navegador.

Uso:
    class MiForm(Formulario):            # en vez de forms.Form
    class MiForm(FormularioModelo):      # en vez de forms.ModelForm
    class MiForm(MensajesPropios, AuthenticationForm):   # formularios de Django ya hechos

Qué hace:
1. Reemplaza los mensajes genéricos de Django («Este campo es obligatorio», «Introduzca un número
   entero»…) por mensajes nuestros, claros y en español, con los límites ya formateados ($10.000.000).
2. Marca cada campo con su regla (data-validar="rut", "celular", "codigo-carta"…) para que
   static/js/validaciones.js lo revise mientras se escribe, con los mismos mensajes que el servidor.
   El servidor siempre vuelve a validar: la revisión del navegador es una ayuda, no la protección.
"""

from django import forms
from django.core.exceptions import NON_FIELD_ERRORS


def _miles(numero):
    return f"{numero:,}".replace(",", ".")


MENSAJES_GENERALES = {
    "required": "Completa este campo.",
    "invalid_choice": "Elige una opción válida de la lista.",
}

MENSAJES_POR_TIPO = [
    # (tipo de campo, mensajes) — el primero que calce gana, por eso los más específicos van antes
    (forms.BooleanField, {"required": "Debes marcar esta casilla para continuar."}),
    (forms.ImageField, {
        "invalid_image": "El archivo no es una imagen válida (usa JPG, PNG o WEBP).",
        "invalid": "No se recibió un archivo válido.", "empty": "El archivo está vacío.",
        "missing": "No se recibió el archivo.",
    }),
    (forms.FileField, {
        "invalid": "No se recibió un archivo válido.", "empty": "El archivo está vacío.",
        "missing": "No se recibió el archivo.",
    }),
    (forms.EmailField, {"invalid": "Escribe un correo válido, por ejemplo nombre@correo.cl."}),
    (forms.IntegerField, {"invalid": "Escribe un número entero, sin puntos, comas ni letras."}),
    # Las fechas se eligen en el calendario desplegable (static/js/calendario.js), no se escriben
    (forms.DateTimeField, {"required": "Elige la fecha y la hora en el calendario.",
                           "invalid": "Elige una fecha y hora válidas en el calendario."}),
    (forms.DateField, {"required": "Elige una fecha en el calendario.",
                       "invalid": "Elige una fecha válida en el calendario."}),
    (forms.ModelChoiceField, {"invalid_choice": "Elige una opción válida de la lista."}),
    (forms.ChoiceField, {"invalid_choice": "Elige una opción válida de la lista."}),
]

# Regla del navegador según el nombre del campo (cada formulario puede cambiarla con `validaciones_navegador`)
VALIDACION_POR_NOMBRE = {
    "username": "usuario",
    "first_name": "nombre-persona",
    "last_name": "nombre-persona",
    "apellido_materno": "nombre-persona",
    "nombre_jugador": "nombre-persona",
    "cliente_nombre": "nombre-persona",
    "contacto": "nombre-persona",
    "telefono": "celular",
    "rut": "rut",
    "codigo_barras": "codigo-barras",
    "documento": "documento",
    "id_bandai": "id-bandai",
    "nombre": "texto",
    "formato": "texto",
    "motivo": "texto",
    "password1": "clave",
    "new_password1": "clave",
    "password2": "confirmar-clave",
    "new_password2": "confirmar-clave",
}

# Mensajes propios para campos con validadores de Django (por ejemplo, el usuario)
MENSAJES_POR_NOMBRE = {
    "username": {
        "invalid": "El usuario solo puede tener letras, números y los signos @ . + - _ (sin espacios).",
        "unique": "Ese nombre de usuario ya está en uso. Prueba con otro.",
    },
    "email": {"unique": "Ya existe una cuenta con este correo."},
}

# Textos que deben tener un mínimo de caracteres (el servidor exige lo mismo con validar_texto)
MINIMO_POR_NOMBRE = {"motivo": 3}


def _mensajes_de_django(campo):
    """Los mensajes por defecto de Django para este tipo de campo (para no pisar mensajes propios
    que ya definió el formulario, como el de aceptar la política de privacidad)."""
    mensajes = {}
    for clase in reversed(type(campo).__mro__):
        mensajes.update(getattr(clase, "default_error_messages", {}))
    return mensajes


class MensajesPropios:
    """Mezcla para cualquier formulario: mensajes propios y reglas para el navegador."""

    # Por formulario: {"nombre_del_campo": "regla"} para cambiar o agregar reglas del navegador
    validaciones_navegador = {}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for nombre, campo in self.fields.items():
            self._poner_mensajes(campo)
            campo.error_messages.update(MENSAJES_POR_NOMBRE.get(nombre, {}))
            self._poner_regla(nombre, campo)

    def _poner_mensajes(self, campo):
        de_django = _mensajes_de_django(campo)
        propios = dict(MENSAJES_GENERALES)
        for tipo, mensajes in MENSAJES_POR_TIPO:
            if isinstance(campo, tipo):
                propios.update(mensajes)
                break
        # Límites con el número ya formateado («No puede ser más de 10.000.000.»)
        if getattr(campo, "max_value", None) is not None:
            propios["max_value"] = f"No puede ser más de {_miles(campo.max_value)}."
        if getattr(campo, "min_value", None) is not None:
            propios["min_value"] = f"Debe ser {_miles(campo.min_value)} o más."
        if getattr(campo, "max_length", None) is not None:
            propios["max_length"] = f"Máximo {campo.max_length} caracteres (escribiste %(show_value)d)."
        if getattr(campo, "min_length", None) is not None:
            propios["min_length"] = f"Mínimo {campo.min_length} caracteres (escribiste %(show_value)d)."
        for codigo, mensaje in propios.items():
            # Solo reemplaza los mensajes genéricos de Django, no los que el formulario ya personalizó
            if campo.error_messages.get(codigo, de_django.get(codigo)) == de_django.get(codigo):
                campo.error_messages[codigo] = mensaje
        if campo.error_messages["required"] != propios["required"]:
            # Mensaje propio de este campo (ej. aceptar la política): el navegador muestra el mismo
            campo.widget.attrs["data-mensaje-requerido"] = campo.error_messages["required"]

    def _poner_regla(self, nombre, campo):
        regla = self.validaciones_navegador.get(nombre, VALIDACION_POR_NOMBRE.get(nombre))
        if isinstance(campo.widget, forms.MultiWidget):
            regla = None  # campos compuestos (ej. teléfono con país): los valida el servidor
        if regla:
            campo.widget.attrs.setdefault("data-validar", regla)
        if nombre in MINIMO_POR_NOMBRE:
            campo.widget.attrs.setdefault("data-minimo", MINIMO_POR_NOMBRE[nombre])

    def _update_errors(self, errors):
        """ModelForm: mensajes propios cuando un dato se repite (restricciones de unicidad de la base de datos)."""
        for campo, lista in getattr(errors, "error_dict", {}).items():
            for error in lista:
                if error.code == "unique" and campo in self.fields:
                    etiqueta = str(self.fields[campo].label or campo).lower()
                    propio = MENSAJES_POR_NOMBRE.get(campo, {}).get("unique")
                    error.message, error.params = propio or f"Ya existe un registro con este {etiqueta}.", None
                elif error.code == "unique_together" and campo == NON_FIELD_ERRORS and error.params:
                    datos = str(error.params.get("field_labels", "")).lower()
                    error.message, error.params = f"Ya existe un registro con el mismo {datos}.", None
        super()._update_errors(errors)


class Formulario(MensajesPropios, forms.Form):
    """forms.Form con mensajes propios y reglas para el navegador."""


class FormularioModelo(MensajesPropios, forms.ModelForm):
    """forms.ModelForm con mensajes propios y reglas para el navegador."""


# --- Teléfono con el prefijo del país fuera del número ---


class TelefonoWidget(forms.MultiWidget):
    """Lista de países (prefijo «+56») y el número al lado. Guarda «+56912345678»."""

    template_name = "widgets/telefono.html"

    def __init__(self, attrs=None):
        from .validadores import PAISES_TELEFONO

        # maxlength alcanza para pegar «+56 9 1234 5678»; validaciones.js deja solo números y el largo de cada país
        numero = {"inputmode": "tel", "autocomplete": "tel-national", "placeholder": "9 1234 5678", "maxlength": 20}
        numero.update(attrs or {})
        super().__init__([
            forms.Select(choices=PAISES_TELEFONO, attrs={"aria-label": "País (prefijo)", "class": "telefono-pais"}),
            forms.TextInput(attrs=numero),
        ])

    def decompress(self, value):
        from .validadores import separar_telefono

        return list(separar_telefono(value)) if value else ["56", ""]

    def value_from_datadict(self, data, files, name):
        # También acepta el número en un solo campo «telefono» (formularios antiguos y pruebas)
        if f"{name}_1" not in data and name in data:
            return [None, data.get(name, "")]
        return super().value_from_datadict(data, files, name)


class TelefonoField(forms.Field):
    """Campo de teléfono con país. `solo_celular=True`: en Chile solo celulares (clientes y personal)."""

    widget = TelefonoWidget

    def __init__(self, *args, solo_celular=True, **kwargs):
        self.solo_celular = solo_celular
        super().__init__(*args, **kwargs)

    def to_python(self, value):
        from .validadores import normalizar_telefono_pais

        codigo, numero = (value or [None, ""])[:2] if isinstance(value, (list, tuple)) else (None, value)
        return normalizar_telefono_pais(codigo, numero, self.solo_celular)

    def validate(self, value):
        if self.required and not value:
            raise forms.ValidationError(self.error_messages["required"], code="required")
