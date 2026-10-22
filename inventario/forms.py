from django import forms

from .models import Carta, Categoria, MovimientoStock, Producto, StockCarta


class ProductoForm(forms.ModelForm):
    """Datos del producto. El stock NO está aquí: se cambia con movimientos."""

    class Meta:
        model = Producto
        fields = (
            "nombre", "categoria", "expansion", "descripcion", "imagen",
            "precio", "stock_minimo", "stock_critico",
        )
        widgets = {"descripcion": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["categoria"].queryset = Categoria.objects.filter(activo=True)

    def clean_precio(self):
        precio = self.cleaned_data["precio"]
        if precio <= 0:
            raise forms.ValidationError("El precio debe ser mayor a 0.")
        return precio

    def clean(self):
        datos = super().clean()
        minimo = datos.get("stock_minimo")
        critico = datos.get("stock_critico")
        if minimo is not None and critico is not None and critico > minimo:
            self.add_error("stock_critico", "El stock crítico no puede ser mayor al stock mínimo.")
        return datos


class ProductoCrearForm(ProductoForm):
    stock_inicial = forms.IntegerField(min_value=0, initial=0, label="Stock inicial")


class CartaForm(forms.ModelForm):
    class Meta:
        model = Carta
        fields = ("codigo", "variante", "nombre", "expansion", "rareza", "tipo", "color", "imagen")

    def clean_codigo(self):
        return self.cleaned_data["codigo"].strip().upper()


class StockCartaForm(forms.Form):
    """Agrega un estado/idioma nuevo a una carta, con su precio y stock inicial."""

    estado = forms.ChoiceField(choices=StockCarta.Estado.choices)
    idioma = forms.ChoiceField(choices=StockCarta.Idioma.choices, initial=StockCarta.Idioma.INGLES)
    precio = forms.IntegerField(min_value=1, label="Precio (IVA incluido)")
    stock_inicial = forms.IntegerField(min_value=0, initial=0, label="Stock inicial")

    def __init__(self, *args, carta, **kwargs):
        self.carta = carta
        super().__init__(*args, **kwargs)

    def clean(self):
        datos = super().clean()
        existe = StockCarta.objects.filter(
            carta=self.carta, estado=datos.get("estado"), idioma=datos.get("idioma")
        ).exists()
        if existe:
            raise forms.ValidationError("Esta carta ya tiene ese estado e idioma registrado.")
        return datos


class PrecioForm(forms.Form):
    precio = forms.IntegerField(min_value=1, label="Precio")


class MovimientoForm(forms.Form):
    """Entrada, salida o (solo administrador) ajuste de stock desde el inventario."""

    tipo = forms.ChoiceField()
    cantidad = forms.IntegerField(
        min_value=0, help_text="En un ajuste, escriba el stock real contado."
    )
    motivo = forms.CharField(max_length=255, help_text="Ej: compra a distribuidor, carta dañada, conteo físico.")

    def __init__(self, *args, permitir_ajuste=False, **kwargs):
        super().__init__(*args, **kwargs)
        Tipo = MovimientoStock.Tipo
        opciones = [(Tipo.ENTRADA, Tipo.ENTRADA.label), (Tipo.SALIDA, Tipo.SALIDA.label)]
        if permitir_ajuste:
            opciones.append((Tipo.AJUSTE, Tipo.AJUSTE.label))
        self.fields["tipo"].choices = opciones

    def clean(self):
        datos = super().clean()
        if datos.get("tipo") != MovimientoStock.Tipo.AJUSTE and datos.get("cantidad") == 0:
            self.add_error("cantidad", "La cantidad debe ser mayor a 0.")
        return datos
