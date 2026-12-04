from django.contrib import admin

from .models import Solicitud


@admin.register(Solicitud)
class SolicitudAdmin(admin.ModelAdmin):
    """Solo lectura: las solicitudes se aprueban o rechazan desde el panel (gestion:solicitudes)."""

    list_display = ("folio", "tipo", "estado", "solicitante", "fecha", "revisada_por")
    list_filter = ("tipo", "estado")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
