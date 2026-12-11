from django.urls import path

from . import views

app_name = "compras"

urlpatterns = [
    # Público y clientes
    path("", views.se_busca, name="se_busca"),
    path("como-vender/", views.como_vender, name="como_vender"),
    path("agendar/", views.agendar, name="agendar"),
    path("mis-visitas/", views.mis_citas, name="mis_citas"),
    path("mis-visitas/<int:pk>/cancelar/", views.cancelar_mi_cita, name="cancelar_mi_cita"),
    # Administrador: cartas buscadas
    path("buscadas/", views.lista_buscadas, name="lista_buscadas"),
    path("buscadas/nueva/", views.crear_buscada, name="crear_buscada"),
    path("buscadas/<int:pk>/editar/", views.editar_buscada, name="editar_buscada"),
    path("buscadas/<int:pk>/estado/", views.cambiar_estado_buscada, name="cambiar_estado_buscada"),
    # Personal: agenda, tasación y compras registradas
    path("agenda/", views.agenda, name="agenda"),
    path("visitas/<int:pk>/tasar/", views.tasar, name="tasar"),
    path("visitas/<int:pk>/cerrar/", views.cerrar_cita_personal, name="cerrar_cita"),
    path("registro/", views.lista_compras, name="lista_compras"),
    path("registro/<int:pk>/", views.detalle_compra, name="detalle_compra"),
]
