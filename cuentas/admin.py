from django import forms
from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from django.contrib.auth.forms import UserChangeForm

from config.formularios import MensajesPropios
from config.validadores import normalizar_celular, validar_nombre_persona

from .models import Usuario


class UsuarioAdminForm(MensajesPropios, UserChangeForm):
    """El panel de administración de Django valida igual que el sitio (celular, nombres y correo único)."""

    def clean_first_name(self):
        return validar_nombre_persona(self.cleaned_data.get("first_name"))

    def clean_last_name(self):
        return validar_nombre_persona(self.cleaned_data.get("last_name"), "El apellido paterno")

    def clean_apellido_materno(self):
        return validar_nombre_persona(self.cleaned_data.get("apellido_materno"), "El apellido materno")

    def clean_telefono(self):
        return normalizar_celular(self.cleaned_data.get("telefono"))

    def clean_email(self):
        email = (self.cleaned_data.get("email") or "").strip()
        if email and Usuario.objects.filter(email__iexact=email).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("Ya existe una cuenta con ese correo.")
        return email


@admin.register(Usuario)
class UsuarioAdmin(UserAdmin):
    form = UsuarioAdminForm
    search_fields = ("username", "first_name", "last_name", "apellido_materno", "email")
    list_display = ("username", "email", "email_verificado", "first_name", "last_name", "apellido_materno", "rol", "is_active")
    list_filter = ("rol", "is_active", "email_verificado", "is_staff")
    fieldsets = UserAdmin.fieldsets + (("Datos de la tienda", {"fields": ("apellido_materno", "rol", "telefono", "email_verificado")}),)
    add_fieldsets = UserAdmin.add_fieldsets + (("Datos de la tienda", {"fields": ("rol", "telefono")}),)
