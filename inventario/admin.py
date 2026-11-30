from django.contrib import admin

from .models import Carta, Categoria, Expansion, HistorialPrecio, MovimientoStock, Producto, StockCarta

# Expansiones y categorías se administran aquí (cambian poco).
# Stock y precios de cartas quedan de solo lectura: se cambian desde la app,
# que usa las funciones de inventario/stock.py y deja registro.


@admin.register(Expansion)
class ExpansionAdmin(admin.ModelAdmin):
    list_display = ("codigo", "nombre", "fecha_lanzamiento")
    search_fields = ("codigo", "nombre")


@admin.register(Categoria)
class CategoriaAdmin(admin.ModelAdmin):
    list_display = ("nombre", "activo")
    list_filter = ("activo",)
    search_fields = ("nombre",)


@admin.register(Producto)
class ProductoAdmin(admin.ModelAdmin):
    list_display = ("sku", "nombre", "categoria", "expansion", "precio", "stock", "activo")
    list_filter = ("categoria", "expansion", "activo")
    search_fields = ("sku", "nombre", "codigo_barras")
    readonly_fields = ("sku", "stock", "costo_promedio")


class StockCartaInline(admin.TabularInline):
    model = StockCarta
    extra = 0
    fields = ("estado", "precio", "stock")
    readonly_fields = ("estado", "precio", "stock")
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Carta)
class CartaAdmin(admin.ModelAdmin):
    list_display = ("codigo", "variante", "nombre", "expansion", "rareza", "tipo", "color", "activo")
    list_filter = ("expansion", "rareza", "tipo", "color", "variante", "activo")
    search_fields = ("codigo", "nombre")
    inlines = [StockCartaInline]


class SoloLecturaAdmin(admin.ModelAdmin):
    """Registros de auditoría: se pueden ver, no crear ni modificar."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(MovimientoStock)
class MovimientoStockAdmin(SoloLecturaAdmin):
    list_display = ("fecha", "tipo", "item", "cantidad", "stock_anterior", "stock_nuevo", "usuario")
    list_filter = ("tipo", "fecha")
    search_fields = ("producto__nombre", "stock_carta__carta__codigo", "stock_carta__carta__nombre", "referencia")


@admin.register(HistorialPrecio)
class HistorialPrecioAdmin(SoloLecturaAdmin):
    list_display = ("fecha", "stock_carta", "precio_anterior", "precio_nuevo", "usuario")
    search_fields = ("stock_carta__carta__codigo", "stock_carta__carta__nombre")
