"""Middleware propio del proyecto."""

from django.conf import settings
from django.utils.cache import add_never_cache_headers


class NoGuardarPaginasConSesion:
    """Las páginas que se ven con la sesión iniciada no se guardan en el navegador.

    Sin esto, después de cerrar sesión, el botón «Atrás» mostraba la copia guardada de la página
    anterior (parecía que la sesión seguía abierta, aunque cualquier clic llevaba al ingreso).
    Con `Cache-Control: no-store` el navegador vuelve a pedir la página y el servidor, ya sin sesión,
    manda a «Ingresar». Las imágenes y archivos estáticos se siguen guardando (no cambian con la sesión).
    """

    def __init__(self, get_response):
        self.get_response = get_response
        self.sin_cambios = tuple(f"/{url.strip('/')}/" for url in (settings.STATIC_URL, settings.MEDIA_URL))

    def __call__(self, request):
        respuesta = self.get_response(request)
        usuario = getattr(request, "user", None)
        if usuario is not None and usuario.is_authenticated and not request.path.startswith(self.sin_cambios):
            add_never_cache_headers(respuesta)
        return respuesta
