from django import forms

from config.formularios import Formulario
from config.validadores import CANTIDAD_MAXIMA, validar_texto


class MotivoSolicitudForm(Formulario):
    motivo = forms.CharField(max_length=255, label="Motivo", help_text="Explica qué pasó, para que el administrador decida.")

    def clean_motivo(self):
        return validar_texto(self.cleaned_data.get("motivo"), "El motivo", minimo=3)


class CorreccionMovimientoForm(MotivoSolicitudForm):
    cantidad_correcta = forms.IntegerField(
        min_value=0, max_value=CANTIDAD_MAXIMA, label="Cantidad correcta",
        help_text="La cantidad que debió registrarse (0 si el movimiento no debió hacerse).",
    )
    field_order = ["cantidad_correcta", "motivo"]


class ResolverSolicitudForm(Formulario):
    comentario = forms.CharField(max_length=255, required=False, label="Comentario para el vendedor")
