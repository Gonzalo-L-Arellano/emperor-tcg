from django.urls import path

from . import views

app_name = "tienda"

urlpatterns = [
    path("cartas/", views.catalogo_cartas, name="catalogo_cartas"),
    path("cartas/<int:pk>/", views.detalle_carta, name="detalle_carta"),
    path("sellado/", views.catalogo_sellado, name="catalogo_sellado"),
    path("sellado/<int:pk>/", views.detalle_producto, name="detalle_producto"),
]
