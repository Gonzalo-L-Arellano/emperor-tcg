from django import forms

from .models import Venta


class AgregarForm(forms.Form):
    """Agregar un producto o carta al carrito del POS."""

    tipo = forms.ChoiceField(choices=[("producto", "Producto"), ("carta", "Carta")], widget=forms.HiddenInput)
    item_id = forms.IntegerField(widget=forms.HiddenInput)
    cantidad = forms.IntegerField(min_value=1, initial=1)


class ConfirmarVentaForm(forms.Form):
    medio_pago = forms.ChoiceField(
        choices=[(valor, nombre) for valor, nombre in Venta.MedioPago.choices if valor != Venta.MedioPago.WEBPAY]
    )
    descuento = forms.IntegerField(min_value=0, initial=0, label="Descuento ($)")
    cliente_nombre = forms.CharField(max_length=150, required=False, label="Nombre del cliente (opcional)")


class AnularVentaForm(forms.Form):
    motivo = forms.CharField(max_length=255, label="Motivo de la anulación")
