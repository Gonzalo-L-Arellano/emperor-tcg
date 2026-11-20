from django import forms


class AgregarForm(forms.Form):
    cantidad = forms.IntegerField(min_value=1, max_value=99, initial=1)


class CambiarCantidadForm(forms.Form):
    # 0 quita la línea del carrito
    cantidad = forms.IntegerField(min_value=0, max_value=99)
