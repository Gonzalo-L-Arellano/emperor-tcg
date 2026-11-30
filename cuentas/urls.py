from django.contrib.auth import views as auth_views
from django.urls import path, reverse_lazy

from . import views
from .forms import RecuperarClaveForm

app_name = "cuentas"

urlpatterns = [
    # Sesión (vistas de Django)
    path(
        "ingresar/",
        views.IngresarView.as_view(),
        name="login",
    ),
    path("salir/", auth_views.LogoutView.as_view(), name="logout"),
    # Registro y perfil
    path("registro/", views.registro, name="registro"),
    path("perfil/", views.perfil, name="perfil"),
    path("perfil/editar/", views.editar_perfil, name="editar_perfil"),
    path("confirmar-correo/", views.verificacion_pendiente, name="verificacion_pendiente"),
    path("confirmar-correo/<uidb64>/<token>/", views.verificar_correo, name="verificar_correo"),
    path(
        "perfil/clave/",
        auth_views.PasswordChangeView.as_view(
            template_name="cuentas/cambiar_clave.html",
            success_url=reverse_lazy("cuentas:perfil"),
        ),
        name="cambiar_clave",
    ),
    # Recuperar contraseña por correo (vistas de Django; el enlace vence en PASSWORD_RESET_TIMEOUT)
    path(
        "recuperar/",
        auth_views.PasswordResetView.as_view(
            form_class=RecuperarClaveForm,
            template_name="cuentas/recuperar_clave.html",
            success_url=reverse_lazy("cuentas:recuperar_enviado"),
        ),
        name="recuperar_clave",
    ),
    path(
        "recuperar/enviado/",
        auth_views.PasswordResetDoneView.as_view(template_name="cuentas/recuperar_enviado.html"),
        name="recuperar_enviado",
    ),
    path(
        "recuperar/<uidb64>/<token>/",
        auth_views.PasswordResetConfirmView.as_view(
            template_name="cuentas/restablecer_clave.html",
            success_url=reverse_lazy("cuentas:clave_restablecida"),
        ),
        name="restablecer_clave",
    ),
    path(
        "recuperar/listo/",
        auth_views.PasswordResetCompleteView.as_view(template_name="cuentas/clave_restablecida.html"),
        name="clave_restablecida",
    ),
    # Vendedores (administrador)
    path("vendedores/", views.vendedores, name="vendedores"),
    path("vendedores/nuevo/", views.crear_vendedor, name="crear_vendedor"),
    path("vendedores/<int:pk>/editar/", views.editar_vendedor, name="editar_vendedor"),
    path("vendedores/<int:pk>/estado/", views.cambiar_estado_vendedor, name="cambiar_estado_vendedor"),
]
