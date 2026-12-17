"""
Caja física del local: apertura, ingresos y retiros de efectivo, arqueo y cierre del día.

Ciclo de cada día:

    abrir_caja(usuario, efectivo_inicial)                 # sin apertura no se vende en el local
    registrar_movimiento_caja(usuario, tipo, motivo, monto, detalle)   # el dueño saca plata, sencillo...
    cerrar_caja(usuario, efectivo_contado, observacion)   # arqueo: se compara lo contado con lo esperado
    reabrir_caja(cierre, usuario, motivo)                 # solo el administrador, solo el día actual

Efectivo esperado (lo que debería haber en la caja):

    inicial + ventas en efectivo + ingresos − retiros − devoluciones en efectivo − compras a clientes en efectivo

- Ventas: las del local (POS) registradas ese día, también las que después se anularon: el dinero entró;
  si se devolvió, la devolución se resta el día en que se hizo (Venta.medio_reembolso = EFECTIVO).
- Las ventas web no pasan por la caja (se pagan con Webpay).
"""

from django.db import IntegrityError, transaction
from django.db.models import Count, Sum
from django.utils import timezone

from compras.models import Compra

from .models import AperturaCaja, CierreCaja, MovimientoCaja, ReaperturaCaja, Venta

MEDIOS_CAJA = {
    "total_efectivo": Venta.MedioPago.EFECTIVO,
    "total_debito": Venta.MedioPago.DEBITO,
    "total_credito": Venta.MedioPago.CREDITO,
    "total_transferencia": Venta.MedioPago.TRANSFERENCIA,
}

# Estados de la caja del día (para el menú, el POS y la página Caja)
SIN_ABRIR, ABIERTA, CERRADA = "sin_abrir", "abierta", "cerrada"


class CajaError(Exception):
    """Error de negocio de la caja (no está abierta, monto inválido, retiro mayor a lo que hay...)."""


def caja_cerrada(fecha=None):
    return CierreCaja.objects.filter(fecha=fecha or timezone.localdate()).exists()


def estado_caja(fecha=None):
    """SIN_ABRIR, ABIERTA o CERRADA para el día (hoy por defecto)."""
    fecha = fecha or timezone.localdate()
    if CierreCaja.objects.filter(fecha=fecha).exists():
        return CERRADA
    if AperturaCaja.objects.filter(fecha=fecha).exists():
        return ABIERTA
    return SIN_ABRIR


def exigir_caja_abierta(accion="hacer esto"):
    """Lanza CajaError si la caja de hoy no está abierta (sin abrir o ya cerrada)."""
    estado = estado_caja()
    if estado == SIN_ABRIR:
        raise CajaError(f"La caja de hoy no está abierta. Ábrela en «Caja» para {accion}.")
    if estado == CERRADA:
        raise CajaError(f"La caja de hoy ya está cerrada: no se puede {accion}. Pide al administrador reabrirla.")


def _suma(queryset, campo):
    return queryset.aggregate(suma=Sum(campo))["suma"] or 0


def ventas_de_caja(fecha):
    """Ventas del local registradas ese día (pagadas o anuladas después; las del POS nunca quedan pendientes)."""
    return Venta.objects.filter(canal=Venta.Canal.POS, fecha__date=fecha).exclude(estado=Venta.Estado.PENDIENTE)


def devoluciones_del_dia(fecha):
    """Ventas (local o web) cuyo dinero se devolvió ese día."""
    return Venta.objects.filter(reembolsada=True, fecha_reembolso__date=fecha)


def resumen_del_dia(fecha):
    """Todo lo que pasó por la caja ese día y el efectivo que debería haber."""
    ventas = ventas_de_caja(fecha)
    resumen = {campo: _suma(ventas.filter(medio_pago=medio), "total") for campo, medio in MEDIOS_CAJA.items()}
    resumen["cantidad_ventas"] = ventas.count()
    resumen["total_ventas"] = sum(resumen[campo] for campo in MEDIOS_CAJA)

    anuladas = ventas.filter(estado=Venta.Estado.ANULADA).aggregate(cantidad=Count("id"), suma=Sum("total"))
    resumen["anuladas_cantidad"] = anuladas["cantidad"]
    resumen["anuladas_total"] = anuladas["suma"] or 0

    devoluciones = devoluciones_del_dia(fecha)
    resumen["devoluciones_efectivo"] = _suma(devoluciones.filter(medio_reembolso=Venta.MedioReembolso.EFECTIVO), "total")
    resumen["devoluciones_otros"] = _suma(devoluciones.exclude(medio_reembolso=Venta.MedioReembolso.EFECTIVO), "total")
    resumen["devoluciones_cantidad"] = devoluciones.count()

    web = Venta.objects.filter(canal=Venta.Canal.WEB, estado=Venta.Estado.PAGADA, fecha__date=fecha).aggregate(
        cantidad=Count("id"), suma=Sum("total")
    )
    resumen["web_cantidad"] = web["cantidad"]
    resumen["web_total"] = web["suma"] or 0

    compras = Compra.objects.filter(fecha__date=fecha)
    resumen["compras_efectivo"] = _suma(compras.filter(medio_pago=Compra.MedioPago.EFECTIVO), "total")
    resumen["compras_transferencia"] = _suma(compras.filter(medio_pago=Compra.MedioPago.TRANSFERENCIA), "total")

    movimientos = MovimientoCaja.objects.filter(fecha_caja=fecha)
    resumen["ingresos_efectivo"] = _suma(movimientos.filter(tipo=MovimientoCaja.Tipo.INGRESO), "monto")
    resumen["retiros_efectivo"] = _suma(movimientos.filter(tipo=MovimientoCaja.Tipo.RETIRO), "monto")

    apertura = AperturaCaja.objects.filter(fecha=fecha).select_related("usuario").first()
    resumen["apertura"] = apertura
    resumen["efectivo_inicial"] = apertura.efectivo_inicial if apertura else 0
    resumen["efectivo_esperado"] = (
        resumen["efectivo_inicial"] + resumen["total_efectivo"] + resumen["ingresos_efectivo"]
        - resumen["retiros_efectivo"] - resumen["devoluciones_efectivo"] - resumen["compras_efectivo"]
    )
    # Compatibilidad con el resumen del inicio del panel
    resumen["efectivo_ventas_menos_compras"] = resumen["total_efectivo"] - resumen["compras_efectivo"]
    return resumen


def efectivo_disponible(fecha=None):
    return resumen_del_dia(fecha or timezone.localdate())["efectivo_esperado"]


def exigir_efectivo(monto, accion):
    """Lanza CajaError si en la caja no hay efectivo suficiente para sacar `monto`."""
    disponible = efectivo_disponible()
    if monto > disponible:
        raise CajaError(
            f"En la caja debería haber ${disponible:,} y no alcanza para {accion} de ${monto:,}. "
            "Si se agregó dinero, regístralo primero como ingreso.".replace(",", ".")
        )


@transaction.atomic
def abrir_caja(usuario, efectivo_inicial, observacion=""):
    """Abre la caja de hoy con su fondo inicial. Devuelve la AperturaCaja. Lanza CajaError."""
    if efectivo_inicial < 0:
        raise CajaError("El efectivo inicial no puede ser negativo.")
    hoy = timezone.localdate()
    if caja_cerrada(hoy):
        raise CajaError("La caja de hoy ya se cerró. Si hay que seguir vendiendo, el administrador debe reabrirla.")
    try:
        with transaction.atomic():
            return AperturaCaja.objects.create(
                fecha=hoy, efectivo_inicial=efectivo_inicial, observacion=" ".join(observacion.split())[:255],
                usuario=usuario,
            )
    except IntegrityError:
        raise CajaError("La caja de hoy ya estaba abierta.") from None


def fondo_sugerido():
    """Fondo de la última apertura (normalmente se parte siempre con el mismo sencillo)."""
    ultima = AperturaCaja.objects.order_by("-fecha").first()
    return ultima.efectivo_inicial if ultima else 0


@transaction.atomic
def registrar_movimiento_caja(usuario, tipo, motivo, monto, detalle=""):
    """Ingreso o retiro de efectivo con su motivo. Devuelve el MovimientoCaja. Lanza CajaError."""
    detalle = " ".join((detalle or "").split())[:255]
    if tipo not in MovimientoCaja.Tipo.values:
        raise CajaError("Tipo de movimiento no válido.")
    if motivo not in MovimientoCaja.MOTIVOS_POR_TIPO[tipo]:
        raise CajaError("El motivo no corresponde al tipo de movimiento.")
    if monto <= 0:
        raise CajaError("El monto debe ser mayor a 0.")
    if motivo in MovimientoCaja.MOTIVOS_OTRO and len(detalle) < 3:
        raise CajaError("Explica el motivo en el detalle.")
    exigir_caja_abierta("registrar movimientos de efectivo")
    if tipo == MovimientoCaja.Tipo.RETIRO:
        exigir_efectivo(monto, "un retiro")
    return MovimientoCaja.objects.create(
        fecha_caja=timezone.localdate(), tipo=tipo, motivo=motivo, monto=monto, detalle=detalle, usuario=usuario,
    )


@transaction.atomic
def cerrar_caja(usuario, efectivo_contado, observacion="", fecha=None):
    """Cierra la caja del día (hoy por defecto) con el efectivo contado. Devuelve el CierreCaja. Lanza CajaError."""
    fecha = fecha or timezone.localdate()
    if efectivo_contado < 0:
        raise CajaError("El efectivo contado no puede ser negativo.")
    if not AperturaCaja.objects.filter(fecha=fecha).exists():
        raise CajaError("La caja de ese día no se abrió: no hay nada que cerrar.")

    resumen = resumen_del_dia(fecha)
    diferencia = efectivo_contado - resumen["efectivo_esperado"]
    if diferencia != 0 and not observacion.strip():
        raise CajaError("Hay una diferencia de efectivo: explícala en la observación.")

    try:
        with transaction.atomic():
            return CierreCaja.objects.create(
                fecha=fecha,
                cantidad_ventas=resumen["cantidad_ventas"],
                **{campo: resumen[campo] for campo in MEDIOS_CAJA},
                compras_efectivo=resumen["compras_efectivo"],
                ingresos_efectivo=resumen["ingresos_efectivo"],
                retiros_efectivo=resumen["retiros_efectivo"],
                devoluciones_efectivo=resumen["devoluciones_efectivo"],
                efectivo_inicial=resumen["efectivo_inicial"],
                efectivo_contado=efectivo_contado,
                diferencia=diferencia,
                observacion=observacion.strip(),
                usuario=usuario,
            )
    except IntegrityError:
        raise CajaError("La caja de ese día ya está cerrada.") from None


@transaction.atomic
def reabrir_caja(cierre, usuario, motivo):
    """Reabre la caja de hoy: guarda una copia del cierre en ReaperturaCaja (quién, cuándo y por qué)
    y borra el cierre para poder seguir vendiendo y cerrar de nuevo. Lanza CajaError."""
    motivo = " ".join((motivo or "").split())
    if cierre.fecha != timezone.localdate():
        raise CajaError("Solo se puede reabrir la caja de hoy.")
    if len(motivo) < 3:
        raise CajaError("Indica el motivo de la reapertura.")
    reapertura = ReaperturaCaja.objects.create(
        fecha_caja=cierre.fecha, motivo=motivo[:255], usuario=usuario, cerrado_por=cierre.usuario,
        fecha_cierre=cierre.fecha_creacion, total_ventas=cierre.total_ventas,
        efectivo_contado=cierre.efectivo_contado, diferencia=cierre.diferencia,
    )
    cierre.delete()
    return reapertura


# --- Libro de caja: cada entrada y salida de efectivo, en orden ---


def libro_de_caja(desde, hasta):
    """Lista de movimientos de efectivo entre dos fechas (incluidas), del más nuevo al más antiguo.

    Cada fila: {"fecha", "tipo", "detalle", "referencia", "entrada", "salida", "usuario"}.
    Junta aperturas, ventas en efectivo del local, ingresos, retiros, devoluciones en efectivo,
    compras a clientes en efectivo, cierres (con su diferencia) y reaperturas (con el cierre que anularon).
    """
    filas = []

    def nombre(usuario):
        return (usuario.get_full_name() or usuario.username) if usuario else ""

    for apertura in AperturaCaja.objects.filter(fecha__range=(desde, hasta)).select_related("usuario"):
        filas.append({"fecha": apertura.fecha_creacion, "tipo": "Apertura de caja", "detalle": apertura.observacion,
                      "referencia": "", "entrada": apertura.efectivo_inicial, "salida": 0,
                      "usuario": nombre(apertura.usuario), "clase": "apertura"})
    ventas = Venta.objects.filter(
        canal=Venta.Canal.POS, medio_pago=Venta.MedioPago.EFECTIVO, fecha__date__range=(desde, hasta),
    ).exclude(estado=Venta.Estado.PENDIENTE).select_related("vendedor")
    for venta in ventas:
        detalle = venta.nombre_cliente or ""
        if venta.estado == Venta.Estado.ANULADA:
            detalle = f"{detalle} (anulada después)".strip()
        filas.append({"fecha": venta.fecha, "tipo": "Venta en efectivo", "detalle": detalle, "referencia": venta.folio,
                      "entrada": venta.total, "salida": 0, "usuario": nombre(venta.vendedor), "clase": "venta",
                      "venta_id": venta.pk})
    for movimiento in MovimientoCaja.objects.filter(fecha_caja__range=(desde, hasta)).select_related("usuario"):
        ingreso = movimiento.tipo == MovimientoCaja.Tipo.INGRESO
        filas.append({"fecha": movimiento.fecha, "tipo": movimiento.get_motivo_display(), "detalle": movimiento.detalle,
                      "referencia": "", "entrada": movimiento.monto if ingreso else 0,
                      "salida": 0 if ingreso else movimiento.monto, "usuario": nombre(movimiento.usuario),
                      "clase": "ingreso" if ingreso else "retiro"})
    devoluciones = Venta.objects.filter(
        reembolsada=True, medio_reembolso=Venta.MedioReembolso.EFECTIVO, fecha_reembolso__date__range=(desde, hasta),
    ).select_related("reembolsada_por")
    for venta in devoluciones:
        filas.append({"fecha": venta.fecha_reembolso, "tipo": "Devolución a cliente", "detalle": venta.motivo_anulacion,
                      "referencia": venta.folio, "entrada": 0, "salida": venta.total,
                      "usuario": nombre(venta.reembolsada_por), "clase": "devolucion", "venta_id": venta.pk})
    compras = Compra.objects.filter(medio_pago=Compra.MedioPago.EFECTIVO, fecha__date__range=(desde, hasta))
    for compra in compras.select_related("cliente", "registrada_por"):
        filas.append({"fecha": compra.fecha, "tipo": "Compra de cartas a cliente", "detalle": nombre(compra.cliente),
                      "referencia": compra.folio, "entrada": 0, "salida": compra.total,
                      "usuario": nombre(compra.registrada_por), "clase": "compra", "compra_id": compra.pk})
    for cierre in CierreCaja.objects.filter(fecha__range=(desde, hasta)).select_related("usuario"):
        if cierre.diferencia < 0:
            resultado = f"Contado ${cierre.efectivo_contado:,}; faltaron ${-cierre.diferencia:,}"
        elif cierre.diferencia > 0:
            resultado = f"Contado ${cierre.efectivo_contado:,}; sobraron ${cierre.diferencia:,}"
        else:
            resultado = f"Contado ${cierre.efectivo_contado:,}; cuadró"
        filas.append({"fecha": cierre.fecha_creacion, "tipo": "Cierre de caja", "detalle": resultado.replace(",", "."),
                      "referencia": "", "entrada": 0, "salida": 0, "usuario": nombre(cierre.usuario),
                      "clase": "cierre", "cierre_id": cierre.pk})
    for reapertura in ReaperturaCaja.objects.filter(fecha_caja__range=(desde, hasta)).select_related(
        "usuario", "cerrado_por"
    ):
        contado = f"${reapertura.efectivo_contado:,}".replace(",", ".")
        detalle = (f"{reapertura.motivo}. Anuló el cierre de las {timezone.localtime(reapertura.fecha_cierre):%H:%M} "
                   f"de {nombre(reapertura.cerrado_por)} (contado {contado})")
        filas.append({"fecha": reapertura.fecha, "tipo": "Reapertura de caja", "detalle": detalle, "referencia": "",
                      "entrada": 0, "salida": 0, "usuario": nombre(reapertura.usuario), "clase": "reapertura"})
    filas.sort(key=lambda fila: fila["fecha"], reverse=True)
    return filas
