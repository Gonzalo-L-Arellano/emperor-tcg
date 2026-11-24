from django.urls import path

from . import views

app_name = "gestion"

urlpatterns = [
    path("", views.inicio, name="inicio"),
    path("buscar/", views.buscar, name="buscar"),
    path("clientes/", views.clientes, name="clientes"),
    path("clientes/<int:pk>/", views.detalle_cliente, name="detalle_cliente"),
    path("torneos/", views.torneos, name="torneos"),
]
