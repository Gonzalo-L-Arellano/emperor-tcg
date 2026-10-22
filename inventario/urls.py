from django.urls import path

from . import views

app_name = "inventario"

urlpatterns = [
    # Productos sellados
    path("productos/", views.lista_productos, name="lista_productos"),
    path("productos/nuevo/", views.crear_producto, name="crear_producto"),
    path("productos/<int:pk>/editar/", views.editar_producto, name="editar_producto"),
    path("productos/<int:pk>/estado/", views.cambiar_estado_producto, name="cambiar_estado_producto"),
    path("productos/<int:pk>/stock/", views.movimiento_producto, name="movimiento_producto"),
    # Cartas sueltas
    path("cartas/", views.lista_cartas, name="lista_cartas"),
    path("cartas/nueva/", views.crear_carta, name="crear_carta"),
    path("cartas/<int:pk>/", views.detalle_carta, name="detalle_carta"),
    path("cartas/<int:pk>/editar/", views.editar_carta, name="editar_carta"),
    path("cartas/<int:pk>/agregar-estado/", views.agregar_stock_carta, name="agregar_stock_carta"),
    path("cartas/stock/<int:pk>/precio/", views.cambiar_precio_carta, name="cambiar_precio_carta"),
    path("cartas/stock/<int:pk>/movimiento/", views.movimiento_carta, name="movimiento_carta"),
    # Historial
    path("movimientos/", views.lista_movimientos, name="lista_movimientos"),
]
