"""Elige el diseño de la página: tienda pública o panel de gestión (menú lateral claro).

Las plantillas siguen usando {% extends "base.html" %}; base.html extiende `plantilla_base`.
También marca en el menú lateral la sección en que está la página (`menu_activo`).
"""

from ventas import caja

from .consultas import reembolsos_pendientes, retiros_por_preparar
from .models import Solicitud

# Páginas de la cuenta que el personal también ve dentro del panel
PAGINAS_CUENTA = {"cuentas:perfil", "cuentas:editar_perfil", "cuentas:cambiar_clave"}

# Opción del menú lateral -> vistas que la marcan (nombre exacto o prefijo terminado en "*")
SECCIONES_MENU = {
    "inicio": ["gestion:inicio", "gestion:buscar"],
    "pos": ["ventas:pos*"],
    "ventas": ["ventas:lista_ventas", "ventas:detalle_venta", "ventas:anular_venta"],
    "caja": ["ventas:caja", "ventas:abrir_caja", "ventas:cierre_caja", "ventas:detalle_cierre", "ventas:lista_cierres",
             "ventas:movimiento_caja", "ventas:libro_caja", "ventas:reabrir_caja"],
    "retiros": ["ventas:retiros"],
    "reembolsos": ["ventas:reembolsos", "ventas:reembolsar"],
    "clientes": ["gestion:clientes", "gestion:detalle_cliente"],
    "agenda": ["compras:agenda", "compras:tasar", "compras:cerrar_cita"],
    "compras": ["compras:lista_compras", "compras:detalle_compra"],
    "buscadas": ["compras:lista_buscadas", "compras:crear_buscada", "compras:editar_buscada"],
    "cartas": ["inventario:lista_cartas", "inventario:detalle_carta", "inventario:crear_carta", "inventario:editar_carta",
               "inventario:movimiento_carta", "inventario:kardex_carta", "inventario:agregar_stock_carta"],
    "productos": ["inventario:lista_productos", "inventario:crear_producto", "inventario:editar_producto",
                  "inventario:movimiento_producto", "inventario:kardex_producto"],
    "aperturas": ["inventario:lista_aperturas", "inventario:crear_apertura", "inventario:detalle_apertura"],
    "recepciones": ["inventario:lista_recepciones", "inventario:crear_recepcion", "inventario:detalle_recepcion"],
    "proveedores": ["inventario:lista_proveedores", "inventario:crear_proveedor", "inventario:editar_proveedor"],
    "movimientos": ["inventario:lista_movimientos"],
    "precios": ["inventario:historial_precios"],
    "expansiones": ["inventario:lista_expansiones", "inventario:crear_expansion", "inventario:editar_expansion"],
    "categorias": ["inventario:lista_categorias", "inventario:crear_categoria", "inventario:editar_categoria"],
    "importar": ["inventario:importar_*", "inventario:plantilla_*"],
    "qr": ["inventario:seleccionar_qr", "inventario:imprimir_qr"],
    "torneos": ["gestion:torneos", "torneos:gestionar_torneo", "torneos:crear_torneo", "torneos:editar_torneo",
                "torneos:registrar_resultados", "torneos:suspender_torneo", "torneos:inscribir"],
    "mis_solicitudes": ["gestion:mis_solicitudes", "gestion:solicitar_correccion"],
    "solicitudes": ["gestion:solicitudes"],
    "reportes": ["reportes:*"],
    "vendedores": ["cuentas:vendedores", "cuentas:crear_vendedor", "cuentas:editar_vendedor"],
    "perfil": list(PAGINAS_CUENTA),
}


# Estado de la caja de hoy junto a «Caja» en el menú
ESTADOS_CAJA = {
    caja.ABIERTA: {"clave": caja.ABIERTA, "corto": "Abierta", "texto": "La caja de hoy está abierta"},
    caja.CERRADA: {"clave": caja.CERRADA, "corto": "Cerrada", "texto": "La caja de hoy ya se cerró"},
    caja.SIN_ABRIR: {"clave": caja.SIN_ABRIR, "corto": "Sin abrir", "texto": "Abre la caja para vender en el local"},
}


def seccion_del_menu(vista):
    for seccion, vistas in SECCIONES_MENU.items():
        for nombre in vistas:
            if vista == nombre or (nombre.endswith("*") and vista.startswith(nombre[:-1])):
                return seccion
    return ""


def es_personal(usuario):
    return usuario.is_authenticated and (usuario.es_administrador or usuario.es_vendedor)


def panel(request):
    if not es_personal(request.user):
        return {"plantilla_base": "base_publica.html"}
    vista = request.resolver_match.view_name if request.resolver_match else ""
    if not (getattr(request, "zona_gestion", False) or vista in PAGINAS_CUENTA):
        return {"plantilla_base": "base_publica.html"}
    contexto = {
        "plantilla_base": "base_gestion.html",
        "aviso_retiros": retiros_por_preparar().count(),
        "menu_activo": seccion_del_menu(vista),
        "menu_estado_caja": ESTADOS_CAJA[caja.estado_caja()],
    }
    if request.user.es_administrador:
        contexto["aviso_reembolsos"] = reembolsos_pendientes().count()
        contexto["aviso_solicitudes"] = Solicitud.objects.filter(estado=Solicitud.Estado.PENDIENTE).count()
    return contexto
