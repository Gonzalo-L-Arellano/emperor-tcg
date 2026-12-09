from django.urls import path

from . import views

app_name = "ventas"

urlpatterns = [
    # POS
    path("pos/", views.pos, name="pos"),
    path("pos/agregar/", views.pos_agregar, name="pos_agregar"),
    path("pos/cantidad/", views.pos_cantidad, name="pos_cantidad"),
    path("pos/quitar/", views.pos_quitar, name="pos_quitar"),
    path("pos/vaciar/", views.pos_vaciar, name="pos_vaciar"),
    path("pos/confirmar/", views.pos_confirmar, name="pos_confirmar"),
    # Ventas
    path("", views.lista_ventas, name="lista_ventas"),
    path("exportar/", views.exportar_ventas, name="exportar_ventas"),
    path("<int:pk>/", views.detalle_venta, name="detalle_venta"),
    path("<int:pk>/anular/", views.anular, name="anular_venta"),
    # Retiro en tienda y reembolsos (ventas web)
    path("retiros/", views.retiros, name="retiros"),
    path("<int:pk>/lista-para-retiro/", views.marcar_lista, name="marcar_lista"),
    path("<int:pk>/entregar/", views.entregar, name="entregar"),
    path("reembolsos/", views.reembolsos, name="reembolsos"),
    path("<int:pk>/reembolsar/", views.reembolsar, name="reembolsar"),
    # Caja: apertura, ingresos y retiros, cierre e historial
    path("caja/", views.caja_del_dia, name="caja"),
    path("caja/abrir/", views.abrir_caja, name="abrir_caja"),
    path("caja/<str:tipo>/registrar/", views.movimiento_caja, name="movimiento_caja"),
    path("caja/cerrar/", views.cierre_caja, name="cierre_caja"),
    path("caja/libro/", views.libro_caja, name="libro_caja"),
    path("caja/cierres/", views.lista_cierres, name="lista_cierres"),
    path("caja/cierres/<int:pk>/", views.detalle_cierre, name="detalle_cierre"),
    path("caja/cierres/<int:pk>/reabrir/", views.reabrir_caja, name="reabrir_caja"),
    # Cliente
    path("mis-compras/", views.mis_compras, name="mis_compras"),
    path("mis-compras/<int:pk>/", views.detalle_compra, name="detalle_compra"),
]
