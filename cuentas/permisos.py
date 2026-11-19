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

from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied

from .models import Usuario


def rol_requerido(*roles):
    """Permite el acceso solo a usuarios autenticados con alguno de los roles indicados.

    - Usuario anónimo: se redirige al login (y vuelve a la página al ingresar).
    - Usuario con otro rol: error 403 (prohibido).
    """

    def decorador(vista):
        @wraps(vista)
        def envoltura(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path())
            if request.user.rol not in roles:
                raise PermissionDenied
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
            return vista(request, *args, **kwargs)

        return envoltura

    return decorador


# Atajos para los casos más comunes
solo_administrador = rol_requerido(Usuario.Rol.ADMINISTRADOR)
solo_personal = rol_requerido(Usuario.Rol.ADMINISTRADOR, Usuario.Rol.VENDEDOR)
