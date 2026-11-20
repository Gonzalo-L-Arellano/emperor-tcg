"""Horario para recibir cartas, definido por el dueño.

Lunes a sábado de 16:00 a 20:00, visitas de 30 minutos y un cliente a la vez.
Para cambiarlo, basta con modificar estas constantes.
"""

from datetime import datetime, time, timedelta

from django.utils import formats, timezone

DIAS_DE_ATENCION = (0, 1, 2, 3, 4, 5)  # lunes = 0 ... sábado = 5
HORA_INICIO = time(16, 0)
HORA_FIN = time(20, 0)
MINUTOS_POR_CITA = 30
DIAS_PARA_AGENDAR = 14  # se puede agendar hasta dos semanas adelante
HORAS_DE_ANTICIPACION = 1  # no se puede agendar para dentro de menos de una hora


def bloques_del_dia(dia):
    """Inicio de cada bloque de un día (con zona horaria). Vacío si ese día no se atiende."""
    if dia.weekday() not in DIAS_DE_ATENCION:
        return []
    zona = timezone.get_current_timezone()
    actual = datetime.combine(dia, HORA_INICIO, tzinfo=zona)
    fin = datetime.combine(dia, HORA_FIN, tzinfo=zona)
    duracion = timedelta(minutes=MINUTOS_POR_CITA)
    bloques = []
    while actual + duracion <= fin:
        bloques.append(actual)
        actual += duracion
    return bloques


def primera_hora_posible():
    return timezone.now() + timedelta(hours=HORAS_DE_ANTICIPACION)


def es_bloque_valido(fecha_hora):
    """True si es el inicio de un bloque de atención, con la anticipación mínima y dentro del plazo."""
    local = timezone.localtime(fecha_hora)
    ultimo_dia = timezone.localdate() + timedelta(days=DIAS_PARA_AGENDAR)
    return (
        local in bloques_del_dia(local.date())
        and fecha_hora >= primera_hora_posible()
        and local.date() <= ultimo_dia
    )


def bloques_disponibles(ocupados, hasta=None):
    """Bloques libres desde ahora hasta DIAS_PARA_AGENDAR (y antes de `hasta`, si se indica).

    `ocupados`: conjunto de fechas/horas ya tomadas.
    """
    minimo = primera_hora_posible()
    hoy = timezone.localdate()
    libres = []
    for dias in range(DIAS_PARA_AGENDAR + 1):
        for bloque in bloques_del_dia(hoy + timedelta(days=dias)):
            if bloque >= minimo and bloque not in ocupados and (hasta is None or bloque < hasta):
                libres.append(bloque)
    return libres


def bloques_agrupados_por_dia(bloques):
    """Opciones para un <select> con un grupo por día: [("sábado 21/11", [(valor, "16:30"), ...]), ...]."""
    grupos = {}
    for bloque in bloques:
        local = timezone.localtime(bloque)
        dia = formats.date_format(local, "l d/m").capitalize()
        grupos.setdefault(dia, []).append((local.isoformat(), local.strftime("%H:%M")))
    return list(grupos.items())
