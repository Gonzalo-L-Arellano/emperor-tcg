from django import forms

from config.formularios import Formulario
from config.validadores import CANTIDAD_MAXIMA, MONTO_CAJA_MAXIMO, validar_nombre_persona, validar_texto

from .models import Venta


class AgregarForm(Formulario):
    """Agregar un producto o carta al carrito del POS."""

    tipo = forms.ChoiceField(choices=[("producto", "Producto"), ("carta", "Carta")], widget=forms.HiddenInput)
    item_id = forms.IntegerField(min_value=1, widget=forms.HiddenInput)
    cantidad = forms.IntegerField(min_value=1, max_value=CANTIDAD_MAXIMA, initial=1)


class ConfirmarVentaForm(Formulario):
    medio_pago = forms.ChoiceField(
        choices=[(valor, nombre) for valor, nombre in Venta.MedioPago.choices if valor != Venta.MedioPago.WEBPAY]
    )
    descuento = forms.IntegerField(min_value=0, max_value=MONTO_CAJA_MAXIMO, initial=0, label="Descuento ($)")
    cliente_nombre = forms.CharField(max_length=150, required=False, label="Nombre del cliente (opcional)")

    def clean_cliente_nombre(self):
        return validar_nombre_persona(self.cleaned_data.get("cliente_nombre"), "El nombre del cliente")


class AnularVentaForm(Formulario):
    motivo = forms.CharField(max_length=255, label="Motivo de la anulación")

    def clean_motivo(self):
        return validar_texto(self.cleaned_data.get("motivo"), "El motivo", minimo=3)


class CierreCajaForm(Formulario):
    efectivo_inicial = forms.IntegerField(min_value=0, max_value=MONTO_CAJA_MAXIMO, initial=0, label="Efectivo inicial ($)",
                                          help_text="Fondo con que abrió la caja")
    efectivo_contado = forms.IntegerField(min_value=0, max_value=MONTO_CAJA_MAXIMO, label="Efectivo contado ($)",
                                          help_text="Todo el efectivo que hay en la caja ahora")
    observacion = forms.CharField(max_length=255, required=False, label="Observación",
                                  help_text="Obligatoria si hay diferencia")

    def clean_observacion(self):
        return validar_texto(self.cleaned_data.get("observacion"), "La observación", minimo=3)
