from django.contrib import admin

from .models import CierreCaja, DetalleVenta, ReaperturaCaja, Venta

# Solo lectura: las ventas se crean y anulan desde la app (ventas/servicios.py),
# que mueve el stock y calcula el IVA.


class DetalleVentaInline(admin.TabularInline):
    model = DetalleVenta
    extra = 0
    fields = ("descripcion", "cantidad", "precio_unitario", "subtotal")
    readonly_fields = fields
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Venta)
class VentaAdmin(admin.ModelAdmin):
    list_display = ("folio", "fecha", "canal", "estado", "medio_pago", "total", "vendedor", "requiere_reembolso")
    list_filter = ("canal", "estado", "medio_pago", "requiere_reembolso", "fecha")
    search_fields = ("folio", "cliente_nombre", "cliente__username")
    inlines = [DetalleVentaInline]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(CierreCaja)
class CierreCajaAdmin(admin.ModelAdmin):
    list_display = ("fecha", "cantidad_ventas", "total_efectivo", "efectivo_contado", "diferencia", "usuario")
    date_hierarchy = "fecha"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(ReaperturaCaja)
class ReaperturaCajaAdmin(admin.ModelAdmin):
    """Solo lectura: es el registro de auditoría de las cajas reabiertas."""

    list_display = ("fecha_caja", "usuario", "fecha", "motivo", "cerrado_por", "total_ventas", "diferencia")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
