"""
Recepción de mercadería de proveedores (producto sellado).

    recepcion = registrar_recepcion(proveedor, "F-1234", fecha, [(producto, 24, 2500), ...], usuario)

Todo o nada: valida todas las líneas y, dentro de una transacción, crea la recepción, sus
detalles y un movimiento RECEPCION por línea con su costo (recalcula el costo promedio).
"""

from django.db import transaction

from .models import DetalleRecepcion, MovimientoStock, Recepcion
from .stock import registrar_movimiento


class RecepcionError(Exception):
    pass


@transaction.atomic
def registrar_recepcion(proveedor, documento, fecha_documento, lineas, usuario, observacion=""):
    documento = (documento or "").strip()
    if not proveedor.activo:
        raise RecepcionError("El proveedor está desactivado.")
    if not documento:
        raise RecepcionError("Indica el número de factura o guía.")
    if Recepcion.objects.filter(proveedor=proveedor, documento__iexact=documento).exists():
        raise RecepcionError(f"La factura o guía {documento} de {proveedor} ya fue ingresada.")
    if not lineas:
        raise RecepcionError("Agrega al menos un producto.")
    vistos = set()
    for producto, cantidad, costo in lineas:
        if producto.pk in vistos:
            raise RecepcionError(f"{producto} aparece dos veces: suma las cantidades en una sola línea.")
        vistos.add(producto.pk)
        if not producto.activo:
            raise RecepcionError(f"{producto} está dado de baja.")
        if cantidad <= 0 or costo <= 0:
            raise RecepcionError("Cantidades y costos deben ser mayores a 0.")

    recepcion = Recepcion.objects.create(
        proveedor=proveedor, documento=documento, fecha_documento=fecha_documento,
        observacion=observacion, usuario=usuario,
    )
    total = 0
    for producto, cantidad, costo in lineas:
        DetalleRecepcion.objects.create(recepcion=recepcion, producto=producto, cantidad=cantidad, costo_unitario=costo)
        registrar_movimiento(
            producto, MovimientoStock.Tipo.RECEPCION, cantidad, usuario,
            motivo=f"Recepción {recepcion.folio} · {proveedor} · {documento}",
            referencia=recepcion.folio, costo_unitario=costo,
        )
        total += cantidad * costo
    recepcion.total = total
    recepcion.save(update_fields=["total"])
    return recepcion
