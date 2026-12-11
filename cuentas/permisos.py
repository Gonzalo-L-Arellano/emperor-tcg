"""
Permisos por rol, para usar en las vistas de todas las apps.

Uso en vistas basadas en funciones:

    from cuentas.permisos import solo_administrador

    @solo_administrador
    def mi_vista(request): ...

Uso en vistas basadas en clases:

    from django.utils.decorators import method_decorator

    @method_decorator(solo_personal, name="dispatch")
    class MiVista(ListView): ...
"""

from functools import wraps

from django.contrib import messages
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect

from .models import Usuario


def rol_requerido(*roles):
    """Permite el acceso solo a usuarios autenticados con alguno de los roles indicados.

    - Usuario anónimo: se redirige al login (y vuelve a la página al ingresar).
    - Usuario con otro rol: error 403 (prohibido).

    Si el rol es solo de personal, la página se muestra en «modo gestión» (ver _marcar_gestion).
    """
    solo_personal_permitido = Usuario.Rol.CLIENTE not in roles

    def decorador(vista):
        @wraps(vista)
        def envoltura(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path())
            if request.user.rol not in roles:
                raise PermissionDenied
            if solo_personal_permitido:
                _marcar_gestion(request)
            return vista(request, *args, **kwargs)

        return envoltura

    return decorador


def administrador_o_permiso(permiso):
    """Permite el acceso al administrador o a quien tenga el permiso de Django indicado.

    Sirve para funciones del dueño que puede delegar a una persona de confianza
    asignándole el permiso desde /admin/. Ej: @administrador_o_permiso("inventario.imprimir_qr")
    """

    def decorador(vista):
        @wraps(vista)
        def envoltura(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path())
            if not (request.user.es_administrador or request.user.has_perm(permiso)):
                raise PermissionDenied
            _marcar_gestion(request)
            return vista(request, *args, **kwargs)

        return envoltura

    return decorador


def _marcar_gestion(request):
    """Las páginas internas (solo personal) se ven distintas a la tienda pública: base.html usa
    request.zona_gestion para cambiar el color de acento y mostrar el aviso «Modo gestión»."""
    request.zona_gestion = True


# Atajos para los casos más comunes
solo_administrador = rol_requerido(Usuario.Rol.ADMINISTRADOR)
solo_personal = rol_requerido(Usuario.Rol.ADMINISTRADOR, Usuario.Rol.VENDEDOR)


def correo_verificado(vista):
    """Para acciones que dependen del correo del cliente (pagar en la web, agendar una visita,
    inscribirse en un torneo por la web). Usar debajo de @login_required.

    Sin el correo confirmado no muestra un error: avisa y lleva a la página para reenviar el enlace.
    """

    @wraps(vista)
    def envoltura(request, *args, **kwargs):
        if request.user.is_authenticated and not request.user.email_verificado:
            messages.warning(request, "Confirma tu correo para continuar: revisa tu bandeja o pide un enlace nuevo.")
            return redirect("cuentas:verificacion_pendiente")
        return vista(request, *args, **kwargs)

    return envoltura
