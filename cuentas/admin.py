from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import Usuario


@admin.register(Usuario)
class UsuarioAdmin(UserAdmin):
    list_display = ("username", "email", "email_verificado", "first_name", "last_name", "rol", "is_active")
    list_filter = ("rol", "is_active", "email_verificado", "is_staff")
    fieldsets = UserAdmin.fieldsets + (("Datos de la tienda", {"fields": ("rol", "telefono", "email_verificado")}),)
    add_fieldsets = UserAdmin.add_fieldsets + (("Datos de la tienda", {"fields": ("rol", "telefono")}),)
