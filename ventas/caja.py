"""
Cierre de caja diario (solo ventas del POS: es la caja física del local).

Las compras de cartas a clientes pagadas en efectivo salen de esta misma caja y se restan.
Mientras la caja de un día esté cerrada, crear_venta no acepta ventas POS ese día
(y compras no acepta compras pagadas en efectivo).
"""

from django.db import IntegrityError, transaction
from django.db.models import Count, Sum
from django.utils import timezone

from compras.models import Compra

from .models import CierreCaja, Venta

MEDIOS_CAJA = {
    "total_efectivo": Venta.MedioPago.EFECTIVO,
    "total_debito": Venta.MedioPago.DEBITO,
    "total_credito": Venta.MedioPago.CREDITO,
    "total_transferencia": Venta.MedioPago.TRANSFERENCIA,
}


class CajaError(Exception):
    """Error de negocio del cierre de caja."""


def caja_cerrada(fecha=None):
    return CierreCaja.objects.filter(fecha=fecha or timezone.localdate()).exists()


def resumen_del_dia(fecha):
    """Totales del día por medio de pago. Las ventas web se informan aparte (no pasan por la caja)."""
    del_dia = Venta.objects.filter(fecha__date=fecha)
    pagadas_pos = del_dia.filter(canal=Venta.Canal.POS, estado=Venta.Estado.PAGADA)

    resumen = {campo: 0 for campo in MEDIOS_CAJA}
    por_medio = pagadas_pos.values("medio_pago").annotate(suma=Sum("total"))
    for fila in por_medio:
        for campo, medio in MEDIOS_CAJA.items():
            if fila["medio_pago"] == medio:
                resumen[campo] = fila["suma"]

    resumen["cantidad_ventas"] = pagadas_pos.count()
    resumen["total_ventas"] = sum(resumen[campo] for campo in MEDIOS_CAJA)
    anuladas = del_dia.filter(canal=Venta.Canal.POS, estado=Venta.Estado.ANULADA).aggregate(
        cantidad=Count("id"), suma=Sum("total")
    )
    resumen["anuladas_cantidad"] = anuladas["cantidad"]
    resumen["anuladas_total"] = anuladas["suma"] or 0
    web = del_dia.filter(canal=Venta.Canal.WEB, estado=Venta.Estado.PAGADA).aggregate(
        cantidad=Count("id"), suma=Sum("total")
    )
    resumen["web_cantidad"] = web["cantidad"]
    resumen["web_total"] = web["suma"] or 0

    compras = Compra.objects.filter(fecha__date=fecha)
    resumen["compras_efectivo"] = (
        compras.filter(medio_pago=Compra.MedioPago.EFECTIVO).aggregate(suma=Sum("total"))["suma"] or 0
    )
    resumen["compras_transferencia"] = (
        compras.filter(medio_pago=Compra.MedioPago.TRANSFERENCIA).aggregate(suma=Sum("total"))["suma"] or 0
    )
    resumen["efectivo_ventas_menos_compras"] = resumen["total_efectivo"] - resumen["compras_efectivo"]
    return resumen


@transaction.atomic
def cerrar_caja(usuario, efectivo_inicial, efectivo_contado, observacion="", fecha=None):
    """Cierra la caja del día (hoy por defecto) y devuelve el CierreCaja. Lanza CajaError."""
    fecha = fecha or timezone.localdate()
    if efectivo_inicial < 0 or efectivo_contado < 0:
        raise CajaError("Los montos no pueden ser negativos.")

    resumen = resumen_del_dia(fecha)
    diferencia = efectivo_contado - efectivo_inicial - resumen["total_efectivo"] + resumen["compras_efectivo"]
    if diferencia != 0 and not observacion.strip():
        raise CajaError("Hay una diferencia de efectivo: explíquela en la observación.")

    try:
        with transaction.atomic():
            return CierreCaja.objects.create(
                fecha=fecha,
                cantidad_ventas=resumen["cantidad_ventas"],
                **{campo: resumen[campo] for campo in MEDIOS_CAJA},
                compras_efectivo=resumen["compras_efectivo"],
                efectivo_inicial=efectivo_inicial,
                efectivo_contado=efectivo_contado,
                diferencia=diferencia,
                observacion=observacion.strip(),
                usuario=usuario,
            )
    except IntegrityError:
        raise CajaError("La caja de ese día ya está cerrada.")
