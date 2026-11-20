from django.contrib import admin

from .models import CartaBuscada, Cita, Compra, DetalleCompra, ItemCita


@admin.register(CartaBuscada)
class CartaBuscadaAdmin(admin.ModelAdmin):
    list_display = ("carta", "estado_minimo", "cantidad", "porcentaje", "vigente_hasta", "destacada", "activa")
    list_filter = ("activa", "destacada")
    search_fields = ("carta__codigo", "carta__nombre")


class ItemCitaInline(admin.TabularInline):
    model = ItemCita
    extra = 0


@admin.register(Cita)
class CitaAdmin(admin.ModelAdmin):
    list_display = ("fecha_hora", "cliente", "estado")
    list_filter = ("estado",)
    inlines = [ItemCitaInline]


class DetalleCompraInline(admin.TabularInline):
    model = DetalleCompra
    extra = 0
    can_delete = False
    readonly_fields = ("carta_buscada", "stock_carta", "cantidad", "precio_unitario")


@admin.register(Compra)
class CompraAdmin(admin.ModelAdmin):
    """Solo consulta: las compras se registran desde la tasación (compras/servicios.py)."""

    list_display = ("folio", "fecha", "cliente", "medio_pago", "total")
    list_filter = ("medio_pago",)
    inlines = [DetalleCompraInline]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
