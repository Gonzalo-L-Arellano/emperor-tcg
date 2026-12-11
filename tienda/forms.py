from django import forms

from config.formularios import Formulario


class AgregarForm(Formulario):
    cantidad = forms.IntegerField(min_value=1, max_value=99, initial=1)


class CambiarCantidadForm(Formulario):
    # 0 quita la línea del carrito
    cantidad = forms.IntegerField(min_value=0, max_value=99)
