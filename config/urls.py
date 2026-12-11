from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path
from django.views.generic import TemplateView

from . import views

urlpatterns = [
    path("admin/", admin.site.urls),
    path("cuentas/", include("cuentas.urls")),
    path("inventario/", include("inventario.urls")),
    path("ventas/", include("ventas.urls")),
    path("torneos/", include("torneos.urls")),
    path("tienda/", include("tienda.urls")),
    path("compras/", include("compras.urls")),
    path("reportes/", include("reportes.urls")),
    path("gestion/", include("gestion.urls")),
    path("", views.inicio, name="inicio"),
    path("privacidad/", TemplateView.as_view(template_name="privacidad.html"), name="privacidad"),
    path("guia-de-estados/", TemplateView.as_view(template_name="guia_estados.html"), name="guia_estados"),
]

# En desarrollo, Django sirve las imágenes subidas (en producción lo hace el servidor web)
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
