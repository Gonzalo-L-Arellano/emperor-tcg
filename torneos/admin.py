from django.contrib import admin

from .models import Inscripcion, RepartoPremio, Torneo

# Solo lectura: los torneos se gestionan desde la app (torneos/servicios.py),
# que mueve cupos, cobros y premios.


class SoloLectura(admin.ModelAdmin):
    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class RepartoInline(admin.TabularInline):
    model = RepartoPremio
    extra = 0
    can_delete = False
    readonly_fields = ("posicion", "porcentaje")

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Torneo)
class TorneoAdmin(SoloLectura):
    list_display = ("nombre", "fecha_hora", "estado", "cupos", "premios_apartados")
    list_filter = ("estado",)
    search_fields = ("nombre",)
    inlines = [RepartoInline]


@admin.register(Inscripcion)
class InscripcionAdmin(SoloLectura):
    list_display = ("torneo", "nombre", "id_bandai", "venta", "posicion", "premio_sobres")
    list_filter = ("torneo",)
