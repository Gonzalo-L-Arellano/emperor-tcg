"""Reglas de negocio de compras a clientes. Las vistas solo usan estas funciones.

- Solo se compran cartas buscadas (CartaBuscada) vigentes y hasta la cantidad que falta.
- La agenda respeta el horario de compras/horario.py: un cliente por bloque y una visita activa por cliente.
- Al registrar la compra, las cartas entran al inventario con inventario/stock.py (COMPRA_CLIENTE).
"""

from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone

from config.correos import enviar_correo_al_confirmar, url_absoluta

from inventario.models import MovimientoStock, StockCarta
from inventario.stock import registrar_movimiento

from ventas.caja import CajaError, exigir_caja_abierta

from . import horario
from .models import CartaBuscada, Cita, Compra, DetalleCompra, ItemCita, estados_aceptados


class CompraError(Exception):
    """Error de negocio de compras (horario tomado, estado bajo el mínimo, precio sobre el máximo, etc.)."""


def cartas_buscadas_vigentes():
    """Cartas buscadas que hoy se pueden ofrecer: activas, no vencidas y con unidades por comprar.

    Las destacadas primero y luego las que vencen antes. Son pocas, así que se filtran en Python.
    """
    candidatas = CartaBuscada.objects.filter(
        activa=True, vigente_hasta__gt=timezone.now(), carta__activo=True
    ).select_related("carta")
    return [buscada for buscada in candidatas if buscada.cantidad_pendiente > 0]


# --- Agenda ---


@transaction.atomic
def agendar_cita(cliente, fecha_hora, items, comentario=""):
    """Agenda una visita. `items`: lista de (CartaBuscada, cantidad) con cantidad mayor que 0."""
    if not items:
        raise CompraError("Indica qué cartas traes y cuántas.")
    if not horario.es_bloque_valido(fecha_hora):
        raise CompraError("Ese horario no está disponible. Elige otro.")
    if Cita.objects.filter(cliente=cliente, estado=Cita.Estado.AGENDADA, fecha_hora__gte=timezone.now()).exists():
        raise CompraError("Ya tienes una visita agendada. Cancélala si quieres cambiar el horario.")

    for buscada, cantidad in items:
        if not buscada.vigente:
            raise CompraError(f"La tienda ya no busca {buscada.carta}.")
        if cantidad > buscada.cantidad_pendiente:
            raise CompraError(f"De {buscada.carta} la tienda solo busca {buscada.cantidad_pendiente} más.")
        if fecha_hora >= buscada.vigente_hasta:
            raise CompraError(f"La búsqueda de {buscada.carta} vence antes de ese horario. Elige uno más cercano.")

    try:
        with transaction.atomic():
            cita = Cita.objects.create(cliente=cliente, fecha_hora=fecha_hora, comentario=comentario.strip())
    except IntegrityError:
        # Otra persona tomó el mismo bloque al mismo tiempo (lo impide la restricción de la base de datos)
        raise CompraError("Alguien acaba de tomar ese horario. Elige otro.") from None
    ItemCita.objects.bulk_create(
        [ItemCita(cita=cita, carta_buscada=buscada, cantidad=cantidad) for buscada, cantidad in items]
    )
    _avisar_cita(cita, "Visita agendada", "cita_agendada", "compras:mis_citas")
    return cita


def _avisar_cita(cita, asunto, plantilla, url):
    if cita.cliente.email:
        enviar_correo_al_confirmar(
            cita.cliente.email, asunto, plantilla, {"cita": cita, "enlace": url_absoluta(reverse(url))}
        )


def _cerrar(cita, estado, usuario):
    cita.estado = estado
    cita.cerrada_por = usuario
    cita.fecha_cierre = timezone.now()
    cita.save(update_fields=["estado", "cerrada_por", "fecha_cierre"])


@transaction.atomic
def cerrar_cita(cita, estado, usuario):
    """Cancela la visita o la marca como «No asistió» o «Atendida sin compra», y guarda quién lo hizo.

    Con compra, la visita la cierra registrar_compra (queda «Atendida con compra»).
    """
    if estado not in (Cita.Estado.CANCELADA, Cita.Estado.NO_ASISTIO, Cita.Estado.SIN_COMPRA):
        raise CompraError("Estado no válido.")
    cita = Cita.objects.select_for_update().get(pk=cita.pk)
    if cita.estado != Cita.Estado.AGENDADA:
        raise CompraError("Esta visita ya no está agendada.")
    _cerrar(cita, estado, usuario)
    if estado == Cita.Estado.CANCELADA:
        _avisar_cita(cita, "Visita cancelada", "cita_cancelada", "compras:se_busca")
    return cita


# --- Tasación y compra en la tienda ---


@transaction.atomic
def registrar_compra(cita, lineas, medio_pago, usuario, observacion=""):
    """Registra lo que la tienda compró en la visita y lo ingresa al inventario.

    `lineas`: lista de (ItemCita, cantidad, estado, precio_unitario, precio_venta).
    - cantidad 0 = esa carta no se compró.
    - estado: el estado real revisado en la tienda (debe cumplir el mínimo publicado).
    - precio_unitario: lo que se paga por unidad (máximo: lo publicado). Queda como costo de compra.
    - precio_venta: solo si la carta aún no tiene ese estado en el inventario (se crea con ese precio).
    """
    cita = Cita.objects.select_for_update().get(pk=cita.pk)
    if cita.estado != Cita.Estado.AGENDADA:
        raise CompraError("Esta visita ya no está agendada.")
    if medio_pago not in Compra.MedioPago.values:
        raise CompraError("Elige cómo se le paga al cliente.")
    if medio_pago == Compra.MedioPago.EFECTIVO:
        # El efectivo sale de la caja del local: tiene que estar abierta (y no cerrada)
        try:
            exigir_caja_abierta("pagar en efectivo")
        except CajaError as error:
            raise CompraError(str(error)) from None
    compradas = [linea for linea in lineas if linea[1] > 0]
    if not compradas:
        raise CompraError("No hay cartas para comprar. Si no se compró nada, marca la visita como «Sin compra» en la agenda.")

    compra = Compra.objects.create(
        cita=cita, cliente=cita.cliente, medio_pago=medio_pago, registrada_por=usuario, observacion=observacion.strip()
    )
    total = 0
    for item, cantidad, estado, precio_unitario, precio_venta in compradas:
        if item.cita_id != cita.pk:
            raise CompraError("La carta no corresponde a esta visita.")
        buscada = CartaBuscada.objects.select_for_update().select_related("carta").get(pk=item.carta_buscada_id)
        carta = buscada.carta

        if cantidad > buscada.cantidad_pendiente:
            raise CompraError(f"{carta}: la tienda solo busca {buscada.cantidad_pendiente} más.")
        if estado not in estados_aceptados(buscada.estado_minimo):
            raise CompraError(f"{carta}: el estado {estado} no cumple el mínimo publicado ({buscada.estado_minimo}).")
        if not precio_unitario or precio_unitario > buscada.monto_maximo:
            raise CompraError(f"{carta}: el precio por unidad debe estar entre $1 y ${buscada.monto_maximo}.")

        stock_carta = StockCarta.objects.filter(carta=carta, estado=estado).first()
        if stock_carta is None:
            if not precio_venta:
                raise CompraError(f"{carta} en estado {estado} aún no está en el inventario: indica su precio de venta.")
            stock_carta = StockCarta.objects.create(
                carta=carta, estado=estado, precio=precio_venta
            )

        DetalleCompra.objects.create(
            compra=compra, carta_buscada=buscada, stock_carta=stock_carta,
            cantidad=cantidad, precio_unitario=precio_unitario,
        )
        registrar_movimiento(
            stock_carta, MovimientoStock.Tipo.COMPRA_CLIENTE, cantidad, usuario,
            motivo=f"Compra {compra.folio} a cliente", referencia=compra.folio,
            costo_unitario=precio_unitario,  # lo pagado al cliente es el costo de la carta
        )
        total += cantidad * precio_unitario

    compra.total = total
    compra.save(update_fields=["total"])
    _cerrar(cita, Cita.Estado.ATENDIDA, usuario)
    return compra
