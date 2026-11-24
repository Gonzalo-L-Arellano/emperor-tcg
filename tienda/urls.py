from django.urls import path

from . import views

app_name = "tienda"

urlpatterns = [
    path("cartas/", views.catalogo_cartas, name="catalogo_cartas"),
    path("cartas/<int:pk>/", views.detalle_carta, name="detalle_carta"),
    path("sellado/", views.catalogo_sellado, name="catalogo_sellado"),
    path("sellado/<int:pk>/", views.detalle_producto, name="detalle_producto"),
    # Lista de deseos
    path("deseos/", views.mis_deseos, name="mis_deseos"),
    path("deseos/agregar/<int:pk>/", views.agregar_a_deseos, name="agregar_a_deseos"),
    path("deseos/quitar/<int:pk>/", views.quitar_de_deseos, name="quitar_de_deseos"),
    # Carrito
    path("carrito/", views.ver_carrito, name="carrito"),
    path("carrito/agregar/carta/<int:pk>/", views.agregar_carta, name="agregar_carta"),
    path("carrito/agregar/producto/<int:pk>/", views.agregar_producto, name="agregar_producto"),
    path("carrito/<int:pk>/cantidad/", views.cambiar_cantidad, name="cambiar_cantidad"),
    path("carrito/<int:pk>/quitar/", views.quitar_del_carrito, name="quitar_del_carrito"),
    path("carrito/vaciar/", views.vaciar_carrito, name="vaciar_carrito"),
    # Pago con Webpay
    path("pagar/", views.pagar, name="pagar"),
    path("torneos/<int:pk>/inscribirse/", views.inscribirse_torneo, name="inscribirse_torneo"),
    path("pago/retorno/", views.retorno_webpay, name="retorno_webpay"),
    path("pago/<int:pk>/", views.resultado_pago, name="resultado_pago"),
]
