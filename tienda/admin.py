from django.contrib import admin

from .models import ItemCarrito, PagoWebpay


@admin.register(ItemCarrito)
class ItemCarritoAdmin(admin.ModelAdmin):
    list_display = ("cliente", "descripcion", "cantidad", "fecha")
    list_select_related = ("cliente", "producto", "stock_carta__carta")
    search_fields = ("cliente__username",)


@admin.register(PagoWebpay)
class PagoWebpayAdmin(admin.ModelAdmin):
    """Solo consulta: los pagos los registra tienda/webpay.py."""

    list_display = ("orden_compra", "venta", "origen", "monto", "estado", "fecha")
    list_filter = ("estado", "origen")
    search_fields = ("orden_compra", "venta__cliente__username")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
