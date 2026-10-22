from django.contrib.auth import views as auth_views
from django.urls import path, reverse_lazy

from . import views

app_name = "cuentas"

urlpatterns = [
    # Sesión (vistas de Django)
    path(
        "ingresar/",
        auth_views.LoginView.as_view(template_name="cuentas/login.html", redirect_authenticated_user=True),
        name="login",
    ),
    path("salir/", auth_views.LogoutView.as_view(), name="logout"),
    # Registro y perfil
    path("registro/", views.registro, name="registro"),
    path("perfil/", views.perfil, name="perfil"),
    path("perfil/editar/", views.editar_perfil, name="editar_perfil"),
    path(
        "perfil/clave/",
        auth_views.PasswordChangeView.as_view(
            template_name="cuentas/cambiar_clave.html",
            success_url=reverse_lazy("cuentas:perfil"),
        ),
        name="cambiar_clave",
    ),
    # Vendedores (administrador)
    path("vendedores/", views.vendedores, name="vendedores"),
    path("vendedores/nuevo/", views.crear_vendedor, name="crear_vendedor"),
    path("vendedores/<int:pk>/editar/", views.editar_vendedor, name="editar_vendedor"),
    path("vendedores/<int:pk>/estado/", views.cambiar_estado_vendedor, name="cambiar_estado_vendedor"),
]
