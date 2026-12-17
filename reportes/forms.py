from django import forms
from django.utils import timezone

from config.formularios import Formulario


class PeriodoForm(Formulario):
    # type="date" exige el formato AAAA-MM-DD para mostrar la fecha elegida
    desde = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    hasta = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["desde"].widget.attrs["data-no-despues-de"] = "hasta"

    @staticmethod
    def periodo_por_defecto():
        """Del 1 del mes actual a hoy."""
        hoy = timezone.localdate()
        return hoy.replace(day=1), hoy

    def clean(self):
        datos = super().clean()
        if datos.get("desde") and datos.get("hasta") and datos["desde"] > datos["hasta"]:
            raise forms.ValidationError("La fecha «desde» debe ser anterior a «hasta».")
        return datos
