from django.urls import path

from . import views

app_name = "torneos"

urlpatterns = [
    # Públicas
    path("", views.lista_torneos, name="lista_torneos"),
    path("<int:pk>/", views.detalle_torneo, name="detalle_torneo"),
    # Personal
    path("<int:pk>/gestionar/", views.gestionar_torneo, name="gestionar_torneo"),
    path("<int:pk>/inscribir/", views.inscribir, name="inscribir"),
    # Administrador
    path("nuevo/", views.crear, name="crear_torneo"),
    path("<int:pk>/editar/", views.editar, name="editar_torneo"),
    path("<int:pk>/cerrar/", views.cerrar, name="cerrar_inscripciones"),
    path("<int:pk>/resultados/", views.resultados, name="registrar_resultados"),
    path("<int:pk>/suspender/", views.suspender, name="suspender_torneo"),
]
