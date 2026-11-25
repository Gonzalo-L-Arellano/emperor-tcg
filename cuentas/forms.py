from django import forms
from django.contrib.auth.forms import PasswordResetForm, UserCreationForm
from django.utils import timezone

from config.correos import enviar_correo

from .models import Usuario


def validar_email_unico(email, excluir_pk=None):
    """El email no es único en el modelo base de Django; lo exigimos aquí."""
    repetidos = Usuario.objects.filter(email__iexact=email)
    if excluir_pk:
        repetidos = repetidos.exclude(pk=excluir_pk)
    if repetidos.exists():
        raise forms.ValidationError("Ya existe una cuenta con este correo.")
    return email.lower()


class RegistroClienteForm(UserCreationForm):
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


class PerfilForm(forms.ModelForm):
    """Datos personales editables (por el propio usuario o por el administrador para un vendedor)."""

    email = forms.EmailField(label="Correo electrónico")

    class Meta:
        model = Usuario
        fields = ("first_name", "last_name", "email", "telefono")

    def clean_email(self):
        return validar_email_unico(self.cleaned_data["email"], excluir_pk=self.instance.pk)


class RecuperarClaveForm(PasswordResetForm):
    """Recuperar contraseña: igual que el de Django, pero envía con config/correos.py
    (si el correo falla, la página no se cae; el error queda en el log)."""

    def send_mail(self, subject_template_name, email_template_name, context, from_email, to_email,
                  html_email_template_name=None):
        enviar_correo(to_email, "Recupera tu contraseña", "recuperar_clave", context)
