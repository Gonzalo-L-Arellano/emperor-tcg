from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path
from django.views.generic import TemplateView

urlpatterns = [
    path("admin/", admin.site.urls),
    path("cuentas/", include("cuentas.urls")),
    path("inventario/", include("inventario.urls")),
    path("ventas/", include("ventas.urls")),
    path("torneos/", include("torneos.urls")),
    path("", TemplateView.as_view(template_name="inicio.html"), name="inicio"),
]

# En desarrollo, Django sirve las imágenes subidas (en producción lo hace el servidor web)
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
