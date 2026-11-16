"""
Reglas de negocio de los torneos. Las vistas usan SOLO estas funciones.

Cupos: son el stock del producto de inscripción del torneo, así que se cobran y
descuentan con ventas/servicios.py (nunca se vende un cupo que no existe).

Inscripción web (para cuando exista Webpay en `tienda`):

    inscripcion = inscribir_web(torneo, request.user)
    ...ir a Webpay con inscripcion.venta...
    confirmar_pago(inscripcion.venta)   # de ventas.servicios, al volver con pago aprobado
"""

from django.db import transaction

from inventario.models import Categoria, MovimientoStock, Producto
from inventario.stock import StockInsuficiente, ajustar_stock, registrar_movimiento
from ventas.models import Venta
from ventas.servicios import VentaError, anular_venta, crear_venta, crear_venta_pendiente

from .models import Inscripcion, RepartoPremio, Torneo

CATEGORIA_INSCRIPCIONES = "Inscripciones de torneo"


class TorneoError(Exception):
    """Error de negocio de torneos (sin cupos, estado incorrecto, etc.)."""


def _exigir_estado(torneo, *estados):
    if torneo.estado not in estados:
        raise TorneoError(f"No se puede hacer esto con un torneo en estado '{torneo.get_estado_display()}'.")


def _bloquear(torneo):
    return Torneo.objects.select_for_update().get(pk=torneo.pk)


# --- Crear y editar ---


@transaction.atomic
def crear_torneo(datos, precio, usuario):
    """Crea el torneo con su producto de inscripción (precio = inscripción, stock = cupos).

    `datos`: campos del Torneo (nombre, fecha_hora, cupos, premio_producto, ...).
    """
    categoria, _ = Categoria.objects.get_or_create(nombre=CATEGORIA_INSCRIPCIONES)
    producto = Producto.objects.create(
        nombre=f"Inscripción {datos['nombre']} {datos['fecha_hora']:%d/%m/%Y}",
        categoria=categoria, precio=precio, stock_minimo=0, stock_critico=0,
    )
    torneo = Torneo.objects.create(producto_inscripcion=producto, creado_por=usuario, **datos)
    registrar_movimiento(producto, MovimientoStock.Tipo.ENTRADA, torneo.cupos, usuario, "Cupos del torneo", torneo.codigo)
    return torneo


@transaction.atomic
def actualizar_torneo(torneo, cupos, precio, usuario):
    """Cambia cupos y valor de inscripción (solo con inscripciones abiertas). Los demás datos los guarda el formulario."""
    torneo = _bloquear(torneo)
    _exigir_estado(torneo, Torneo.Estado.ABIERTO)
    producto = torneo.producto_inscripcion
    ocupados = torneo.cupos - producto.stock
    if cupos < ocupados:
        raise TorneoError(f"Ya hay {ocupados} inscritos: los cupos no pueden ser menos.")
    if cupos != torneo.cupos:
        ajustar_stock(producto, cupos - ocupados, usuario, f"Cambio de cupos del torneo {torneo.codigo}")
        torneo.cupos = cupos
        torneo.save(update_fields=["cupos"])
    if precio != producto.precio:
        producto.precio = precio
        producto.save(update_fields=["precio"])
    return torneo


def guardar_reparto(torneo, porcentajes):
    """Reemplaza el reparto. `porcentajes`: lista de porcentajes, el primero es el 1° lugar."""
    porcentajes = [p for p in porcentajes if p]
    if porcentajes and sum(porcentajes) != 100:
        raise TorneoError(f"Los porcentajes deben sumar 100 (suman {sum(porcentajes)}).")
    if any(p < 0 for p in porcentajes):
        raise TorneoError("Los porcentajes no pueden ser negativos.")
    with transaction.atomic():
        torneo.reparto.all().delete()
        RepartoPremio.objects.bulk_create(
            RepartoPremio(torneo=torneo, posicion=i, porcentaje=p) for i, p in enumerate(porcentajes, start=1)
        )


# --- Inscripciones ---


def _validar_inscripcion(torneo, jugador, nombre_jugador):
    _exigir_estado(torneo, Torneo.Estado.ABIERTO)
    if jugador is None and not nombre_jugador.strip():
        raise TorneoError("Indique el jugador (cuenta o nombre).")
    if jugador and torneo.inscripciones_pagadas().filter(jugador=jugador).exists():
        raise TorneoError(f"{jugador.username} ya está inscrito en este torneo.")


@transaction.atomic
def inscribir_en_tienda(torneo, vendedor, medio_pago, jugador=None, nombre_jugador="", id_bandai=""):
    """El vendedor inscribe y cobra en el local. Devuelve la Inscripcion."""
    torneo = _bloquear(torneo)
    _validar_inscripcion(torneo, jugador, nombre_jugador)
    try:
        venta = crear_venta(
            [(torneo.producto_inscripcion, 1)], vendedor, canal=Venta.Canal.POS, medio_pago=medio_pago,
            cliente=jugador, cliente_nombre=nombre_jugador.strip(),
        )
    except StockInsuficiente:
        raise TorneoError("No quedan cupos en este torneo.") from None
    except VentaError as error:
        raise TorneoError(str(error)) from None
    return Inscripcion.objects.create(
        torneo=torneo, jugador=jugador, nombre_jugador=nombre_jugador.strip(), id_bandai=id_bandai.strip(), venta=venta
    )


@transaction.atomic
def inscribir_web(torneo, cliente, id_bandai=""):
    """Crea la inscripción con venta PENDIENTE (sin descontar cupo). El cupo se toma al confirmar el pago."""
    torneo = _bloquear(torneo)
    _validar_inscripcion(torneo, cliente, "")
    try:
        venta = crear_venta_pendiente([(torneo.producto_inscripcion, 1)], cliente)
    except StockInsuficiente:
        raise TorneoError("No quedan cupos en este torneo.") from None
    return Inscripcion.objects.create(torneo=torneo, jugador=cliente, id_bandai=id_bandai.strip(), venta=venta)


# --- Cierre, resultados y suspensión ---


@transaction.atomic
def cerrar_inscripciones(torneo, usuario):
    """Cierra inscripciones y aparta del inventario los premios (inscritos × sobres por jugador)."""
    torneo = _bloquear(torneo)
    _exigir_estado(torneo, Torneo.Estado.ABIERTO)

    total = torneo.inscripciones_pagadas().count() * torneo.sobres_por_jugador
    if total and torneo.premio_producto is None:
        raise TorneoError("Defina el producto de premio antes de cerrar.")
    if total and not torneo.reparto.exists():
        raise TorneoError("Defina el reparto de premios antes de cerrar.")
    if total:
        try:
            registrar_movimiento(
                torneo.premio_producto, MovimientoStock.Tipo.PREMIO_TORNEO, total, usuario,
                motivo=f"Premios del torneo {torneo.codigo}", referencia=torneo.codigo,
            )
        except StockInsuficiente:
            raise TorneoError(
                f"No hay stock para apartar {total} unidades de {torneo.premio_producto.nombre} "
                f"(hay {torneo.premio_producto.stock})."
            ) from None

    torneo.premios_apartados = total
    torneo.estado = Torneo.Estado.CERRADO
    torneo.save(update_fields=["premios_apartados", "estado"])
    return torneo


def calcular_premios(total, reparto, posiciones_ocupadas):
    """Reparte `total` unidades según los porcentajes. Devuelve {posicion: cantidad}.

    Se redondea hacia abajo; lo que sobra y la parte de posiciones sin jugador va al 1° lugar.
    Ej: total 15, reparto {1: 50, 2: 30, 3: 20} → {1: 7+1, 2: 4, 3: 3}.
    """
    premios = {}
    for posicion, porcentaje in reparto.items():
        if posicion in posiciones_ocupadas:
            premios[posicion] = total * porcentaje // 100
    if total and 1 in posiciones_ocupadas:
        premios[1] = premios.get(1, 0) + total - sum(premios.values())
    return premios


@transaction.atomic
def registrar_resultados(torneo, posiciones):
    """Guarda posiciones y premios. `posiciones`: {inscripcion_id: posicion} (sin posición = no se incluye)."""
    torneo = _bloquear(torneo)
    _exigir_estado(torneo, Torneo.Estado.CERRADO)

    inscripciones = {i.pk: i for i in torneo.inscripciones_pagadas()}
    if any(pk not in inscripciones for pk in posiciones):
        raise TorneoError("Hay inscripciones que no pertenecen a este torneo.")
    valores = list(posiciones.values())
    if any(p < 1 for p in valores):
        raise TorneoError("Las posiciones deben ser 1 o mayores.")
    if len(valores) != len(set(valores)):
        raise TorneoError("Hay posiciones repetidas.")
    if torneo.premios_apartados and 1 not in valores:
        raise TorneoError("Indique quién quedó en 1° lugar.")

    reparto = dict(torneo.reparto.values_list("posicion", "porcentaje"))
    premios = calcular_premios(torneo.premios_apartados, reparto, set(valores))
    for pk, inscripcion in inscripciones.items():
        inscripcion.posicion = posiciones.get(pk)
        inscripcion.premio_sobres = premios.get(inscripcion.posicion, 0)
        inscripcion.save(update_fields=["posicion", "premio_sobres"])

    torneo.estado = Torneo.Estado.FINALIZADO
    torneo.save(update_fields=["estado"])
    return torneo


@transaction.atomic
def suspender_torneo(torneo, usuario, motivo):
    """Anula todas las inscripciones (las web quedan para reembolso) y devuelve los premios al inventario."""
    if not motivo.strip():
        raise TorneoError("Indique el motivo de la suspensión.")
    torneo = _bloquear(torneo)
    _exigir_estado(torneo, Torneo.Estado.ABIERTO, Torneo.Estado.CERRADO)

    for inscripcion in torneo.inscripciones.select_related("venta"):
        venta = inscripcion.venta
        if venta.estado == Venta.Estado.ANULADA:
            continue
        estaba_pagada = venta.estado == Venta.Estado.PAGADA
        anular_venta(venta, usuario, f"Torneo suspendido: {motivo}")
        if estaba_pagada and venta.canal == Venta.Canal.WEB:
            Venta.objects.filter(pk=venta.pk).update(requiere_reembolso=True)

    if torneo.premios_apartados:
        registrar_movimiento(
            torneo.premio_producto, MovimientoStock.Tipo.ENTRADA, torneo.premios_apartados, usuario,
            motivo=f"Devolución de premios: torneo {torneo.codigo} suspendido", referencia=torneo.codigo,
        )

    torneo.premios_apartados = 0
    torneo.estado = Torneo.Estado.SUSPENDIDO
    torneo.motivo_suspension = motivo.strip()
    torneo.save(update_fields=["premios_apartados", "estado", "motivo_suspension"])
    return torneo
