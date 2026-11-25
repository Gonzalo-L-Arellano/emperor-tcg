from django import forms
from django.core.files.uploadedfile import UploadedFile
from django.core.validators import FileExtensionValidator

from config.validadores import CANTIDAD_MAXIMA, PRECIO_MAXIMO
from django.db.models import Q

from .models import (
    Apertura, Carta, Categoria, Expansion, MovimientoStock, Producto, StockCarta, categorias_de_tienda,
    productos_de_tienda,
)

MAX_IMAGEN_BYTES = 5 * 1024 * 1024
FORMATOS_IMAGEN = ["jpg", "jpeg", "png", "webp"]
AYUDA_IMAGEN = "JPG, PNG o WEBP, máximo 5 MB."


def validar_imagen(imagen):
    """Revisa solo archivos recién subidos (al editar sin cambiar la imagen llega la ya guardada)."""
    if isinstance(imagen, UploadedFile):
        FileExtensionValidator(FORMATOS_IMAGEN, "Solo se aceptan imágenes JPG, PNG o WEBP.")(imagen)
        if imagen.size > MAX_IMAGEN_BYTES:
            raise forms.ValidationError("La imagen no puede superar los 5 MB.")
    return imagen


class ProductoForm(forms.ModelForm):
    """Datos del producto. El stock NO está aquí: se cambia con movimientos."""

    class Meta:
        model = Producto
        fields = (
            "nombre", "categoria", "expansion", "descripcion", "imagen",
            "precio", "stock_minimo", "stock_critico",
        )
        widgets = {"descripcion": forms.Textarea(attrs={"rows": 3})}
        help_texts = {"imagen": AYUDA_IMAGEN}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Solo categorías activas, pero se mantiene la actual al editar aunque la hayan desactivado
        self.fields["categoria"].queryset = categorias_de_tienda().filter(
            Q(activo=True) | Q(pk=self.instance.categoria_id)
        )

    def clean_imagen(self):
        return validar_imagen(self.cleaned_data.get("imagen"))

    def clean_precio(self):
        precio = self.cleaned_data["precio"]
        if precio <= 0:
            raise forms.ValidationError("El precio debe ser mayor a 0.")
        if precio > PRECIO_MAXIMO:
            raise forms.ValidationError(f"El precio no puede superar ${PRECIO_MAXIMO:,}.".replace(",", "."))
        return precio

    def clean(self):
        datos = super().clean()
        minimo = datos.get("stock_minimo")
        critico = datos.get("stock_critico")
        if minimo is not None and minimo > CANTIDAD_MAXIMA:
            self.add_error("stock_minimo", f"Máximo {CANTIDAD_MAXIMA} unidades.")
        if minimo is not None and critico is not None and critico > minimo:
            self.add_error("stock_critico", "El stock crítico no puede ser mayor al stock mínimo.")
        return datos


class ProductoCrearForm(ProductoForm):
    stock_inicial = forms.IntegerField(min_value=0, max_value=CANTIDAD_MAXIMA, initial=0, label="Stock inicial")


class CartaForm(forms.ModelForm):
    class Meta:
        model = Carta
        fields = ("codigo", "variante", "nombre", "expansion", "rareza", "tipo", "color", "imagen")
        help_texts = {"imagen": AYUDA_IMAGEN}

    def clean_codigo(self):
        return self.cleaned_data["codigo"].strip().upper()

    def clean_imagen(self):
        return validar_imagen(self.cleaned_data.get("imagen"))


class ExpansionForm(forms.ModelForm):
    class Meta:
        model = Expansion
        fields = ("codigo", "nombre", "fecha_lanzamiento")
        widgets = {"fecha_lanzamiento": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")}

    def clean_codigo(self):
        return self.cleaned_data["codigo"].strip().upper()


class CategoriaForm(forms.ModelForm):
    class Meta:
        model = Categoria
        fields = ("nombre", "descripcion")
        widgets = {"descripcion": forms.Textarea(attrs={"rows": 3})}

    def clean_nombre(self):
        nombre = self.cleaned_data["nombre"].strip()
        repetida = Categoria.objects.filter(nombre__iexact=nombre).exclude(pk=self.instance.pk).exists()
        if repetida:
            raise forms.ValidationError("Ya existe una categoría con ese nombre.")
        return nombre


class StockCartaForm(forms.Form):
    """Agrega un estado/idioma nuevo a una carta, con su precio y stock inicial."""

    estado = forms.ChoiceField(choices=StockCarta.Estado.choices)
    idioma = forms.ChoiceField(choices=StockCarta.Idioma.choices, initial=StockCarta.Idioma.INGLES)
    precio = forms.IntegerField(min_value=1, max_value=PRECIO_MAXIMO, label="Precio (IVA incluido)")
    stock_inicial = forms.IntegerField(min_value=0, max_value=CANTIDAD_MAXIMA, initial=0, label="Stock inicial")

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
    precio = forms.IntegerField(min_value=1, max_value=PRECIO_MAXIMO, label="Precio")


class AperturaForm(forms.ModelForm):
    class Meta:
        model = Apertura
        fields = ("producto", "cantidad", "observacion")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["producto"].queryset = productos_de_tienda().filter(activo=True, stock__gt=0)
        self.fields["cantidad"].widget.attrs["min"] = 1

    def clean_cantidad(self):
        cantidad = self.cleaned_data["cantidad"]
        if cantidad < 1:
            raise forms.ValidationError("La cantidad debe ser mayor a 0.")
        if cantidad > CANTIDAD_MAXIMA:
            raise forms.ValidationError(f"Máximo {CANTIDAD_MAXIMA} unidades.")
        return cantidad


class CartaAperturaForm(forms.Form):
    """Una fila de cartas obtenidas en una apertura (cartas en inglés)."""

    codigo = forms.CharField(max_length=20, label="Código")
    variante = forms.ChoiceField(choices=Carta.Variante.choices, initial=Carta.Variante.NORMAL)
    estado = forms.ChoiceField(choices=StockCarta.Estado.choices, initial=StockCarta.Estado.NM)
    cantidad = forms.IntegerField(min_value=1, max_value=CANTIDAD_MAXIMA)
    precio = forms.IntegerField(min_value=1, max_value=PRECIO_MAXIMO, required=False, help_text="Solo si el estado aún no existe")

    def clean(self):
        datos = super().clean()
        codigo = datos.get("codigo", "").strip().upper()
        if not codigo or not datos.get("variante") or not datos.get("estado"):
            return datos

        carta = Carta.objects.filter(codigo=codigo, variante=datos["variante"], activo=True).first()
        if carta is None:
            raise forms.ValidationError(f"La carta {codigo} ({datos['variante']}) no existe. Créela primero.")

        datos["carta"] = carta
        datos["stock_carta"] = StockCarta.objects.filter(
            carta=carta, estado=datos["estado"], idioma=StockCarta.Idioma.INGLES
        ).first()
        if datos["stock_carta"] is None and not datos.get("precio"):
            self.add_error("precio", f"{codigo} no tiene el estado {datos['estado']}: indique su precio.")
        return datos


CartasAperturaFormSet = forms.formset_factory(CartaAperturaForm, extra=15)


class ImportarForm(forms.Form):
    archivo = forms.FileField(
        label="Archivo Excel (.xlsx)",
        validators=[FileExtensionValidator(["xlsx"], "Solo se aceptan archivos .xlsx.")],
    )

    def clean_archivo(self):
        archivo = self.cleaned_data["archivo"]
        if archivo.size > 5 * 1024 * 1024:
            raise forms.ValidationError("El archivo no puede superar los 5 MB.")
        return archivo


class MovimientoForm(forms.Form):
    """Entrada, salida o (solo administrador) ajuste de stock desde el inventario."""

    tipo = forms.ChoiceField()
    cantidad = forms.IntegerField(
        min_value=0, max_value=CANTIDAD_MAXIMA, help_text="En un ajuste, escriba el stock real contado."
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
