from django.contrib import admin

from .models import ItemCarrito


@admin.register(ItemCarrito)
class ItemCarritoAdmin(admin.ModelAdmin):
    list_display = ("cliente", "descripcion", "cantidad", "fecha")
    list_select_related = ("cliente", "producto", "stock_carta__carta")
    search_fields = ("cliente__username",)
