from datetime import datetime

from django import forms
from django.forms import formset_factory
from django.utils import timezone

from config.formularios import Formulario, FormularioModelo
from config.validadores import CANTIDAD_MAXIMA, PRECIO_MAXIMO
from inventario.models import Carta, StockCarta

from . import horario
from .models import CartaBuscada, Compra


class CartaBuscadaForm(FormularioModelo):
    validaciones_navegador = {"vigente_hasta": "fecha-futura"}

    class Meta:
        model = CartaBuscada
        fields = ("carta", "estado_minimo", "cantidad", "porcentaje", "vigente_hasta", "destacada")
        widgets = {
            "vigente_hasta": forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Solo cartas con precio NM: es la base de la oferta (y de expansiones no desactivadas)
        self.fields["carta"].queryset = (
            Carta.objects.filter(
                activo=True, expansion__activa=True, stocks__estado=StockCarta.Estado.NM
            )
            .distinct()
            .order_by("codigo", "variante")
        )
        self.fields["carta"].help_text = "Solo aparecen cartas que tienen precio NM."
        self.fields["vigente_hasta"].input_formats = ["%Y-%m-%dT%H:%M"]
        if self.instance.pk:
            # Con compras hechas no se cambia la carta (se perdería el historial)
            self.fields["carta"].disabled = True

    def clean_vigente_hasta(self):
        vigente_hasta = self.cleaned_data["vigente_hasta"]
        if vigente_hasta <= timezone.now():
            raise forms.ValidationError("La fecha de término debe ser futura.")
        return vigente_hasta

    def clean_cantidad(self):
        cantidad = self.cleaned_data["cantidad"]
        if cantidad > CANTIDAD_MAXIMA:
            raise forms.ValidationError(f"Máximo {CANTIDAD_MAXIMA} unidades.")
        if self.instance.pk and cantidad < self.instance.cantidad_comprada:
            raise forms.ValidationError(f"Ya se compraron {self.instance.cantidad_comprada} unidades.")
        return cantidad


class AgendarForm(Formulario):
    """Qué cartas buscadas trae el cliente (y cuántas) y en qué bloque viene."""

    def __init__(self, *args, buscadas, bloques, **kwargs):
        super().__init__(*args, **kwargs)
        self.buscadas = buscadas
        self.lineas = []  # (carta buscada, campo de cantidad) para la plantilla
        for buscada in buscadas:
            nombre = f"cantidad_{buscada.pk}"
            self.fields[nombre] = forms.IntegerField(
                min_value=0, max_value=buscada.cantidad_pendiente, initial=0, required=False, label=str(buscada.carta)
            )
            self.lineas.append((buscada, self[nombre]))
        self.fields["bloque"] = forms.ChoiceField(
            label="Día y hora", choices=[("", "Elige un horario")] + horario.bloques_agrupados_por_dia(bloques)
        )
        self.fields["comentario"] = forms.CharField(
            label="Comentario (opcional)", required=False, max_length=300, widget=forms.Textarea(attrs={"rows": 2})
        )

    def clean(self):
        datos = super().clean()
        self.items = []
        for buscada in self.buscadas:
            cantidad = datos.get(f"cantidad_{buscada.pk}") or 0
            if cantidad > 0:
                self.items.append((buscada, cantidad))
        if not self.items:
            raise forms.ValidationError("Indica al menos una carta y cuántas traes.")
        if datos.get("bloque"):
            datos["fecha_hora"] = datetime.fromisoformat(datos["bloque"])
        return datos


class LineaTasacionForm(Formulario):
    """Una copia de una carta de la visita, revisada en la tienda.

    Va una fila por copia: si el cliente trae 2 copias, cada una puede quedar con su propio estado y precio.
    """

    comprar = forms.BooleanField(required=False, label="Se compra")
    estado = forms.ChoiceField(choices=StockCarta.Estado.choices, label="Estado real")
    precio_unitario = forms.IntegerField(min_value=0, max_value=PRECIO_MAXIMO, required=False, label="Pago")
    precio_venta = forms.IntegerField(
        min_value=1, max_value=PRECIO_MAXIMO, required=False, label="Precio de venta (solo si el estado es nuevo)"
    )

    def clean(self):
        datos = super().clean()
        if datos.get("comprar") and not datos.get("precio_unitario"):
            self.add_error("precio_unitario", "Indica cuánto pagas por esta copia.")
        return datos


LineasTasacionFormSet = formset_factory(LineaTasacionForm, extra=0)


class CierreCompraForm(Formulario):
    medio_pago = forms.ChoiceField(choices=Compra.MedioPago.choices, label="Se le paga con")
    observacion = forms.CharField(
        label="Observación (opcional)", required=False, max_length=500, widget=forms.Textarea(attrs={"rows": 2})
    )
