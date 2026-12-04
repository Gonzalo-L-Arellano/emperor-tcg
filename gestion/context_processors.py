"""Elige el diseño de la página: tienda pública o panel de gestión (menú lateral claro).

Las plantillas siguen usando {% extends "base.html" %}; base.html extiende `plantilla_base`.
"""

from .consultas import reembolsos_pendientes, retiros_por_preparar
from .models import Solicitud

# Páginas de la cuenta que el personal también ve dentro del panel
PAGINAS_CUENTA = {"cuentas:perfil", "cuentas:editar_perfil", "cuentas:cambiar_clave"}


def es_personal(usuario):
    return usuario.is_authenticated and (usuario.es_administrador or usuario.es_vendedor)


def panel(request):
    if not es_personal(request.user):
        return {"plantilla_base": "base_publica.html"}
    vista = request.resolver_match.view_name if request.resolver_match else ""
    if not (getattr(request, "zona_gestion", False) or vista in PAGINAS_CUENTA):
        return {"plantilla_base": "base_publica.html"}
    contexto = {"plantilla_base": "base_gestion.html", "aviso_retiros": retiros_por_preparar().count()}
    if request.user.es_administrador:
        contexto["aviso_reembolsos"] = reembolsos_pendientes().count()
        contexto["aviso_solicitudes"] = Solicitud.objects.filter(estado=Solicitud.Estado.PENDIENTE).count()
    return contexto
