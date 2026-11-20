"""Pago con Webpay Plus de Transbank, en el ambiente de integración (pruebas, sin dinero real).

Flujo:
1. iniciar_pago(): crea la transacción en Transbank con el folio y total de una venta PENDIENTE.
2. El navegador del cliente va a Webpay y paga (o cancela).
3. Transbank devuelve al cliente a la vista de retorno, que llama a confirmar() o anular().
   confirmar() le pregunta el resultado a Transbank (commit) y, si fue aprobado, usa
   ventas.servicios.confirmar_pago, que revisa el stock otra vez antes de marcar la venta pagada.

Las vistas solo usan estas funciones.
"""

from datetime import timedelta

from django.db import transaction
from django.utils import timezone
from transbank.common.integration_api_keys import IntegrationApiKeys
from transbank.common.integration_commerce_codes import IntegrationCommerceCodes
from transbank.error.transbank_error import TransbankError
from transbank.webpay.webpay_plus.transaction import Transaction

from ventas.servicios import anular_venta, confirmar_pago

from . import carrito
from .models import PagoWebpay

# Pasado este tiempo, un pago que nunca volvió de Webpay se da por abandonado (el formulario de Webpay dura menos)
MINUTOS_ABANDONO = 15


class WebpayError(Exception):
    """No se pudo comunicar con Transbank."""


def _transaccion():
    # Código de comercio y llave públicos que Transbank entrega para pruebas. En producción se usaría
    # Transaction.build_for_production(codigo_comercio, llave_secreta), con los datos reales en el .env.
    return Transaction.build_for_integration(IntegrationCommerceCodes.WEBPAY_PLUS, IntegrationApiKeys.WEBPAY)


def iniciar_pago(venta, origen, url_retorno):
    """Crea la transacción para una venta PENDIENTE. Devuelve (url, token) para enviar al cliente a Webpay."""
    try:
        respuesta = _transaccion().create(venta.folio, str(venta.cliente_id), venta.total, url_retorno)
    except TransbankError as error:
        anular_venta(venta, venta.cliente, "No se pudo iniciar el pago en Webpay")
        raise WebpayError("No pudimos conectar con Webpay. Intenta de nuevo en unos minutos.") from error

    PagoWebpay.objects.create(
        venta=venta, origen=origen, orden_compra=venta.folio, token=respuesta["token"], monto=venta.total
    )
    return respuesta["url"], respuesta["token"]


def _cerrar_sin_pago(pago, estado, motivo):
    """Pago que no se concretó: queda con su estado y la venta pendiente se anula (no tocó stock)."""
    pago.estado = estado
    pago.fecha_respuesta = pago.fecha_respuesta or timezone.now()
    pago.save()
    anular_venta(pago.venta, pago.venta.cliente, motivo)
    return pago


@transaction.atomic
def confirmar(token):
    """Vuelta normal desde Webpay: pago aprobado o rechazado. Devuelve el PagoWebpay (o None si no existe)."""
    pago = PagoWebpay.objects.select_for_update().select_related("venta").filter(token=token).first()
    if pago is None or pago.estado != PagoWebpay.Estado.INICIADO:
        return pago  # token desconocido, o ya procesado (por ejemplo, el cliente recargó la página)

    try:
        respuesta = _transaccion().commit(token)
    except TransbankError:
        # Sin commit exitoso Transbank no completa el cargo
        return _cerrar_sin_pago(pago, PagoWebpay.Estado.RECHAZADO, "Webpay no pudo confirmar el pago")

    pago.codigo_respuesta = respuesta.get("response_code")
    pago.fecha_respuesta = timezone.now()
    if respuesta.get("status") != "AUTHORIZED" or respuesta.get("response_code") != 0:
        return _cerrar_sin_pago(pago, PagoWebpay.Estado.RECHAZADO, "Pago rechazado en Webpay")

    pago.estado = PagoWebpay.Estado.APROBADO
    pago.codigo_autorizacion = respuesta.get("authorization_code") or ""
    pago.tipo_pago = respuesta.get("payment_type_code") or ""
    pago.cuotas = respuesta.get("installments_number") or 0
    pago.ultimos_digitos = str((respuesta.get("card_detail") or {}).get("card_number") or "")[-4:]
    pago.save()

    # Revisa el stock otra vez: si se agotó mientras pagaba, la venta queda anulada con reembolso pendiente
    if confirmar_pago(pago.venta) and pago.origen == PagoWebpay.Origen.CARRITO:
        carrito.vaciar(pago.venta.cliente)
    return pago


@transaction.atomic
def anular(token=None, orden_compra=None):
    """El cliente canceló en Webpay (llega TBK_TOKEN) o se agotó el tiempo (llega solo TBK_ORDEN_COMPRA)."""
    pagos = PagoWebpay.objects.select_for_update().select_related("venta")
    pago = pagos.filter(token=token).first() if token else pagos.filter(orden_compra=orden_compra).first()
    if pago is None or pago.estado != PagoWebpay.Estado.INICIADO:
        return pago
    motivo = "Pago cancelado por el cliente en Webpay" if token else "Se agotó el tiempo para pagar en Webpay"
    return _cerrar_sin_pago(pago, PagoWebpay.Estado.ANULADO, motivo)


@transaction.atomic
def anular_abandonados(cliente):
    """Anula los pagos del cliente que nunca volvieron de Webpay (por ejemplo, cerró la pestaña)."""
    limite = timezone.now() - timedelta(minutes=MINUTOS_ABANDONO)
    abandonados = PagoWebpay.objects.select_for_update().select_related("venta").filter(
        venta__cliente=cliente, estado=PagoWebpay.Estado.INICIADO, fecha__lt=limite
    )
    for pago in abandonados:
        _cerrar_sin_pago(pago, PagoWebpay.Estado.ANULADO, "Pago abandonado en Webpay")
