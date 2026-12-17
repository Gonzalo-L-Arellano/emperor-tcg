from django.urls import path

from . import views

app_name = "gestion"

urlpatterns = [
    path("", views.inicio, name="inicio"),
    path("buscar/", views.buscar, name="buscar"),
    path("clientes/", views.clientes, name="clientes"),
    path("clientes/exportar/", views.exportar_clientes, name="exportar_clientes"),
    path("clientes/buscar/", views.buscar_clientes, name="buscar_clientes"),
    path("clientes/<int:pk>/", views.detalle_cliente, name="detalle_cliente"),
    path("torneos/", views.torneos, name="torneos"),
    # Solicitudes de corrección
    path("solicitudes/", views.solicitudes, name="solicitudes"),
    path("solicitudes/<int:pk>/resolver/", views.resolver_solicitud, name="resolver_solicitud"),
    path("mis-solicitudes/", views.mis_solicitudes, name="mis_solicitudes"),
    path("solicitudes/venta/<int:pk>/", views.solicitar_anulacion_venta, name="solicitar_anulacion"),
    path("solicitudes/movimiento/<int:pk>/", views.solicitar_correccion, name="solicitar_correccion"),
]
