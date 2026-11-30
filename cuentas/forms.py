from django import forms
from django.contrib.auth.forms import AuthenticationForm, PasswordResetForm, UserCreationForm
from django.utils import timezone

from config.correos import enviar_correo
from config.validadores import normalizar_celular, validar_nombre_persona

from .models import Usuario
from .seguridad import MINUTOS_BLOQUEO, ingreso_bloqueado, limpiar_fallos, registrar_fallo


def validar_email_unico(email, excluir_pk=None):
    """El email no es único en el modelo base de Django; lo exigimos aquí."""
    repetidos = Usuario.objects.filter(email__iexact=email)
    if excluir_pk:
        repetidos = repetidos.exclude(pk=excluir_pk)
    if repetidos.exists():
        raise forms.ValidationError("Ya existe una cuenta con este correo.")
    return email.lower()


class DatosPersonalesMixin:
    """Nombre, apellido y celular con formato válido (registro, perfil y vendedores)."""

    def clean_first_name(self):
        return validar_nombre_persona(self.cleaned_data.get("first_name"), "El nombre")

    def clean_last_name(self):
        return validar_nombre_persona(self.cleaned_data.get("last_name"), "El apellido")

    def clean_telefono(self):
        return normalizar_celular(self.cleaned_data.get("telefono"))


class RegistroClienteForm(DatosPersonalesMixin, UserCreationForm):
    """Registro público. El rol NO es un campo: siempre queda como Cliente.
    Exige aceptar la política de privacidad y guarda cuándo se aceptó."""

    email = forms.EmailField(label="Correo electrónico")
    acepta_privacidad = forms.BooleanField(
        label="He leído y acepto la política de privacidad",
        error_messages={"required": "Debes aceptar la política de privacidad para crear tu cuenta."},
    )

    class Meta:
        model = Usuario
        fields = ("username", "first_name", "last_name", "email", "telefono")
        labels = {"telefono": "Celular (opcional)"}
        help_texts = {"telefono": "9 dígitos, ej: 9 1234 5678."}

    def clean_email(self):
        return validar_email_unico(self.cleaned_data["email"])

    def save(self, commit=True):
        usuario = super().save(commit=False)
        usuario.rol = Usuario.Rol.CLIENTE
        if self.cleaned_data.get("acepta_privacidad"):
            usuario.fecha_acepta_privacidad = timezone.now()
        if commit:
            usuario.save()
        return usuario


class VendedorCreacionForm(RegistroClienteForm):
    """Lo usa el administrador para crear vendedores."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        del self.fields["acepta_privacidad"]  # el vendedor es personal, no se registra solo

    def save(self, commit=True):
        usuario = super().save(commit=False)
        usuario.rol = Usuario.Rol.VENDEDOR
        if commit:
            usuario.save()
        return usuario


class PerfilForm(DatosPersonalesMixin, forms.ModelForm):
    """Datos personales editables (por el propio usuario o por el administrador para un vendedor)."""

    email = forms.EmailField(label="Correo electrónico")

    class Meta:
        model = Usuario
        fields = ("first_name", "last_name", "email", "telefono")
        labels = {"telefono": "Celular (opcional)"}
        help_texts = {"telefono": "9 dígitos, ej: 9 1234 5678."}

    def clean_email(self):
        return validar_email_unico(self.cleaned_data["email"], excluir_pk=self.instance.pk)


class IngresarForm(AuthenticationForm):
    """Login de Django con límite de intentos fallidos (cuentas/seguridad.py)."""

    def clean(self):
        username = self.cleaned_data.get("username")
        if ingreso_bloqueado(self.request, username):
            raise forms.ValidationError(
                f"Demasiados intentos fallidos. Espera {MINUTOS_BLOQUEO} minutos o recupera tu contraseña.",
                code="bloqueado",
            )
        try:
            datos = super().clean()
        except forms.ValidationError:
            registrar_fallo(self.request, username)
            raise
        limpiar_fallos(self.request, username)
        return datos


class RecuperarClaveForm(PasswordResetForm):
    """Recuperar contraseña: igual que el de Django, pero envía con config/correos.py
    (si el correo falla, la página no se cae; el error queda en el log)."""

    def send_mail(self, subject_template_name, email_template_name, context, from_email, to_email,
                  html_email_template_name=None):
        enviar_correo(to_email, "Recupera tu contraseña", "recuperar_clave", context)
