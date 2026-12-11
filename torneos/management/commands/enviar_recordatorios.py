"""
Envía el correo de recordatorio a los inscritos de los torneos de mañana.

    python manage.py enviar_recordatorios

Se puede correr varias veces al día: cada torneo se recuerda una sola vez.
En la tienda se programa una vez al día con el Programador de tareas de Windows.
"""

from datetime import timedelta

from django.core.management.base import BaseCommand
from django.urls import reverse
from django.utils import timezone

from config.correos import enviar_correo, url_absoluta
from torneos.models import Torneo


class Command(BaseCommand):
    help = "Envía el recordatorio por correo a los inscritos de los torneos de mañana."

    def handle(self, *args, **options):
        manana = timezone.localdate() + timedelta(days=1)
        torneos = Torneo.objects.filter(
            fecha_hora__date=manana,
            estado__in=[Torneo.Estado.ABIERTO, Torneo.Estado.CERRADO],
            recordatorio_enviado=False,
        )
        for torneo in torneos:
            enlace = url_absoluta(reverse("torneos:detalle_torneo", args=[torneo.pk]))
            enviados = 0
            for inscripcion in torneo.inscripciones_pagadas():
                if inscripcion.jugador and inscripcion.jugador.email:
                    enviados += enviar_correo(
                        inscripcion.jugador.email, f"Mañana juegas {torneo.nombre}", "recordatorio_torneo",
                        {"torneo": torneo, "inscripcion": inscripcion, "enlace": enlace},
                    )
            torneo.recordatorio_enviado = True
            torneo.save(update_fields=["recordatorio_enviado"])
            self.stdout.write(f"{torneo.nombre}: {enviados} recordatorio(s) enviado(s).")
        if not torneos:
            self.stdout.write("No hay torneos mañana por recordar.")
