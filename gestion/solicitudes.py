"""
Solicitudes de corrección del vendedor al administrador (modelo gestion.Solicitud).

El vendedor pide; el administrador aprueba (se aplica el cambio) o rechaza (con comentario):

    solicitar_cambio_datos(vendedor, nombre, paterno, materno, motivo)
    solicitar_anulacion(venta, vendedor, motivo)
    solicitar_correccion_movimiento(movimiento, vendedor, cantidad_correcta, motivo)
    aprobar(solicitud, admin, comentario="")
    rechazar(solicitud, admin, comentario)

Un movimiento mal digitado no se edita: al aprobar se registra un movimiento de corrección por la
diferencia que lo referencia (S-00001), así el kardex conserva lo que pasó.
"""

from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from config.validadores import validar_nombre_persona, validar_texto
from inventario.models import MovimientoStock
from inventario.stock import StockInsuficiente, registrar_movimiento
from ventas.models import Venta
from ventas.servicios import VentaError, anular_venta

from .models import Solicitud

DIAS_PARA_CORREGIR = 7
TIPOS_CORREGIBLES = (MovimientoStock.Tipo.ENTRADA, MovimientoStock.Tipo.SALIDA)


class SolicitudError(Exception):
    pass


def _motivo_valido(motivo):
    try:
        return validar_texto(motivo, "El motivo", minimo=3)
    except ValidationError as error:
        raise SolicitudError(" ".join(error.messages))


def _crear(**datos):
    try:
        with transaction.atomic():
            return Solicitud.objects.create(**datos)
    except IntegrityError:
        raise SolicitudError("Ya hay una solicitud pendiente para esto. Espera a que el administrador la revise.")


def _solo_vendedor(usuario):
    if not usuario.es_vendedor:
        raise SolicitudError("Las solicitudes son para vendedores; el administrador hace el cambio directamente.")


# --- El vendedor pide ---


def solicitar_cambio_datos(vendedor, nombre, paterno, materno, motivo):
    _solo_vendedor(vendedor)
    try:
        nombre = validar_nombre_persona(nombre, "El nombre")
        paterno = validar_nombre_persona(paterno, "El apellido paterno")
        materno = validar_nombre_persona(materno, "El apellido materno")
    except ValidationError as error:
        raise SolicitudError(" ".join(error.messages))
    if not (nombre and paterno and materno):
        raise SolicitudError("Completa nombre, apellido paterno y apellido materno.")
    if (nombre, paterno, materno) == (vendedor.first_name, vendedor.last_name, vendedor.apellido_materno):
        raise SolicitudError("Los datos son iguales a los actuales.")
    return _crear(
        tipo=Solicitud.Tipo.DATOS, solicitante=vendedor, motivo=_motivo_valido(motivo),
        nombre=nombre, apellido_paterno=paterno, apellido_materno=materno,
    )


def solicitar_anulacion(venta, vendedor, motivo):
    _solo_vendedor(vendedor)
    if venta.estado == Venta.Estado.ANULADA:
        raise SolicitudError(f"La venta {venta.folio} ya está anulada.")
    return _crear(tipo=Solicitud.Tipo.ANULAR_VENTA, solicitante=vendedor, motivo=_motivo_valido(motivo), venta=venta)


def movimiento_corregible(movimiento, vendedor):
    """El vendedor solo corrige entradas o salidas manuales suyas de los últimos 7 días."""
    return (
        movimiento.usuario_id == vendedor.pk
        and movimiento.tipo in TIPOS_CORREGIBLES
        and movimiento.fecha >= timezone.now() - timedelta(days=DIAS_PARA_CORREGIR)
    )


def solicitar_correccion_movimiento(movimiento, vendedor, cantidad_correcta, motivo):
    _solo_vendedor(vendedor)
    if not movimiento_corregible(movimiento, vendedor):
        raise SolicitudError(
            f"Solo puedes pedir corregir tus entradas o salidas de los últimos {DIAS_PARA_CORREGIR} días."
        )
    if cantidad_correcta is None or cantidad_correcta < 0:
        raise SolicitudError("Indica la cantidad correcta (0 o más).")
    if cantidad_correcta == abs(movimiento.cantidad):
        raise SolicitudError("La cantidad correcta es igual a la registrada.")
    return _crear(
        tipo=Solicitud.Tipo.CORREGIR_MOVIMIENTO, solicitante=vendedor, motivo=_motivo_valido(motivo),
        movimiento=movimiento, cantidad_correcta=cantidad_correcta,
    )


# --- El administrador resuelve ---


def _resolver(solicitud, admin, estado, comentario):
    solicitud.estado = estado
    solicitud.revisada_por = admin
    solicitud.fecha_revision = timezone.now()
    solicitud.comentario = (comentario or "").strip()[:255]
    solicitud.save(update_fields=["estado", "revisada_por", "fecha_revision", "comentario", "movimiento_correccion"])
    return solicitud


def _bloquear_pendiente(solicitud, admin):
    if not admin.es_administrador:
        raise SolicitudError("Solo el administrador revisa las solicitudes.")
    solicitud = Solicitud.objects.select_for_update().get(pk=solicitud.pk)
    if not solicitud.pendiente:
        raise SolicitudError(f"La solicitud {solicitud.folio} ya fue {solicitud.get_estado_display().lower()}.")
    return solicitud


def _corregir_movimiento(solicitud, admin):
    """Registra la diferencia entre lo que se anotó y lo correcto, con la misma dirección del original."""
    original = solicitud.movimiento
    diferencia = solicitud.cantidad_correcta - abs(original.cantidad)
    Tipo = MovimientoStock.Tipo
    # Una entrada que faltó sumar es otra entrada; una salida que faltó restar es otra salida (y al revés)
    if original.tipo == Tipo.ENTRADA:
        tipo = Tipo.ENTRADA if diferencia > 0 else Tipo.SALIDA
    else:
        tipo = Tipo.SALIDA if diferencia > 0 else Tipo.ENTRADA
    costo = original.costo_unitario if tipo == Tipo.ENTRADA and original.tipo == Tipo.ENTRADA else None
    return registrar_movimiento(
        original.item, tipo, abs(diferencia), admin,
        motivo=f"Corrección del movimiento #{original.pk} ({solicitud.folio}): {solicitud.motivo}",
        referencia=solicitud.folio, costo_unitario=costo,
        causa=(original.causa or MovimientoStock.Causa.OTRA) if tipo == Tipo.SALIDA else "",
    )


@transaction.atomic
def aprobar(solicitud, admin, comentario=""):
    solicitud = _bloquear_pendiente(solicitud, admin)
    try:
        if solicitud.tipo == Solicitud.Tipo.DATOS:
            vendedor = solicitud.solicitante
            vendedor.first_name = solicitud.nombre
            vendedor.last_name = solicitud.apellido_paterno
            vendedor.apellido_materno = solicitud.apellido_materno
            vendedor.save(update_fields=["first_name", "last_name", "apellido_materno"])
        elif solicitud.tipo == Solicitud.Tipo.ANULAR_VENTA:
            anular_venta(
                solicitud.venta, admin,
                f"{solicitud.motivo} (pedido por {solicitud.solicitante.username}, {solicitud.folio})",
            )
        else:
            solicitud.movimiento_correccion = _corregir_movimiento(solicitud, admin)
    except (VentaError, StockInsuficiente) as error:
        raise SolicitudError(f"No se pudo aplicar: {error}")
    return _resolver(solicitud, admin, Solicitud.Estado.APROBADA, comentario)


@transaction.atomic
def rechazar(solicitud, admin, comentario):
    if len((comentario or "").strip()) < 3:
        raise SolicitudError("Explica al vendedor por qué se rechaza.")
    solicitud = _bloquear_pendiente(solicitud, admin)
    return _resolver(solicitud, admin, Solicitud.Estado.RECHAZADA, comentario)
