from django import forms
from django.core.files.uploadedfile import UploadedFile
from django.core.validators import FileExtensionValidator
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from config.formularios import Formulario, FormularioModelo, TelefonoField
from config.imagenes import reducir_imagen
from config.validadores import (
    CANTIDAD_MAXIMA, PRECIO_MAXIMO, TEXTO_LARGO_MAXIMO, normalizar_rut, validar_codigo_barras,
    validar_codigo_carta, validar_codigo_expansion, validar_documento, validar_fecha_lanzamiento,
    validar_nombre_persona, validar_texto,
)

from .imagenes_cartas import FORMATOS, MAX_ZIP_BYTES
from .models import (
    Apertura, Carta, Categoria, DetalleRecepcion, Expansion, MovimientoStock, Producto, Proveedor, StockCarta,
    categorias_de_tienda, productos_de_tienda,
)

MAX_IMAGEN_BYTES = 5 * 1024 * 1024
FORMATOS_IMAGEN = ["jpg", "jpeg", "png", "webp"]
AYUDA_IMAGEN = "JPG, PNG o WEBP, máximo 5 MB."


def validar_imagen(imagen):
    """Revisa solo archivos recién subidos (al editar sin cambiar la imagen llega la ya guardada)
    y los achica (config/imagenes.py)."""
    if isinstance(imagen, UploadedFile):
        FileExtensionValidator(FORMATOS_IMAGEN, "Solo se aceptan imágenes JPG, PNG o WEBP.")(imagen)
        if imagen.size > MAX_IMAGEN_BYTES:
            raise forms.ValidationError("La imagen no puede superar los 5 MB.")
        return reducir_imagen(imagen)
    return imagen


def avisar_duplicado(form, campo, tipo, junto=None):
    """Marca un campo para que el navegador avise de inmediato si el dato ya existe (inventario:verificar_duplicado).
    Es solo un aviso para no llenar todo el formulario: el servidor igual rechaza el duplicado al guardar."""
    atributos = form.fields[campo].widget.attrs
    atributos["data-duplicado"] = tipo
    atributos["data-duplicado-url"] = reverse("inventario:verificar_duplicado")
    if junto:
        atributos["data-duplicado-junto"] = junto
    if getattr(form, "instance", None) is not None and form.instance.pk:
        atributos["data-duplicado-excluir"] = form.instance.pk


class ProductoForm(FormularioModelo):
    """Datos del producto. El stock NO está aquí: se cambia con movimientos."""

    class Meta:
        model = Producto
        fields = (
            "nombre", "categoria", "expansion", "codigo_barras", "descripcion", "imagen",
            "precio", "stock_minimo", "stock_critico",
        )
        widgets = {"descripcion": forms.Textarea(attrs={"rows": 3})}
        labels = {"codigo_barras": "Código de barras"}
        help_texts = {"imagen": AYUDA_IMAGEN, "codigo_barras": "Opcional. Escanéalo con el lector o escríbelo (EAN/JAN)."}

    descripcion = forms.CharField(
        required=False, max_length=TEXTO_LARGO_MAXIMO, label="Descripción", widget=forms.Textarea(attrs={"rows": 3})
    )

    def clean_nombre(self):
        nombre = validar_texto(self.cleaned_data.get("nombre"), "El nombre", minimo=3)
        repetido = productos_de_tienda().filter(nombre__iexact=nombre, activo=True).exclude(pk=self.instance.pk)
        if repetido.exists():
            raise forms.ValidationError("Ya existe un producto activo con ese nombre.")
        return nombre

    def clean_codigo_barras(self):
        codigo = validar_codigo_barras(self.cleaned_data.get("codigo_barras"))
        if codigo and Producto.objects.filter(codigo_barras=codigo).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("Ese código de barras ya está asignado a otro producto.")
        return codigo

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        avisar_duplicado(self, "nombre", "producto")
        self.fields["nombre"].widget.attrs["data-minimo"] = 3
        self.fields["stock_critico"].widget.attrs["data-no-mayor-que"] = "stock_minimo"
        # Expansiones desactivadas (anuladas) no se ofrecen, salvo la que ya tiene al editar
        self.fields["expansion"].queryset = Expansion.objects.filter(
            Q(activa=True) | Q(pk=self.instance.expansion_id)
        )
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


class CartaForm(FormularioModelo):
    validaciones_navegador = {"codigo": "codigo-carta"}

    class Meta:
        model = Carta
        fields = ("codigo", "variante", "nombre", "expansion", "rareza", "tipo", "color", "imagen")
        help_texts = {"imagen": AYUDA_IMAGEN, "codigo": "Como aparece en la carta, ej: GD01-001."}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        avisar_duplicado(self, "codigo", "carta", junto="variante")
        # Elige la expansión sola según el código (GD02-… → GD02); se puede cambiar
        self.fields["codigo"].widget.attrs["data-expansion-desde-codigo"] = "expansion"
        # Expansiones desactivadas (anuladas) no se ofrecen; las «Próximamente» sí, para precargar sus cartas
        self.fields["expansion"].queryset = Expansion.objects.filter(
            Q(activa=True) | Q(pk=self.instance.expansion_id)
        )

    def clean_codigo(self):
        return validar_codigo_carta(self.cleaned_data["codigo"])

    def clean_nombre(self):
        return validar_texto(self.cleaned_data.get("nombre"), "El nombre")

    def clean_imagen(self):
        return validar_imagen(self.cleaned_data.get("imagen"))


class CartaCrearForm(CartaForm):
    """Nueva carta con sus estados en un solo paso: precio y stock inicial de cada estado que se tenga.

    Los estados sin precio no se crean (se pueden agregar después desde la ficha).
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for valor, _ in StockCarta.Estado.choices:
            self.fields[f"precio_{valor}"] = forms.IntegerField(
                min_value=1, max_value=PRECIO_MAXIMO, required=False, label="Precio ($)"
            )
            self.fields[f"stock_{valor}"] = forms.IntegerField(
                min_value=0, max_value=CANTIDAD_MAXIMA, required=False, label="Stock inicial"
            )

    def filas_estados(self):
        """[(nombre del estado, campo precio, campo stock)] para dibujar la tabla de estados."""
        return [
            (nombre, self[f"precio_{valor}"], self[f"stock_{valor}"]) for valor, nombre in StockCarta.Estado.choices
        ]

    def estados(self):
        """[(estado, precio, stock inicial)] de los estados con precio."""
        return [
            (valor, self.cleaned_data[f"precio_{valor}"], self.cleaned_data.get(f"stock_{valor}") or 0)
            for valor, _ in StockCarta.Estado.choices
            if self.cleaned_data.get(f"precio_{valor}")
        ]

    def clean(self):
        datos = super().clean()
        for valor, _ in StockCarta.Estado.choices:
            if datos.get(f"stock_{valor}") and not datos.get(f"precio_{valor}"):
                self.add_error(f"precio_{valor}", "Indica el precio de este estado (tiene stock).")
        return datos


class ExpansionForm(FormularioModelo):
    validaciones_navegador = {"codigo": "codigo-expansion", "fecha_lanzamiento": "fecha-lanzamiento"}

    class Meta:
        model = Expansion
        fields = ("codigo", "nombre", "fecha_lanzamiento")
        widgets = {"fecha_lanzamiento": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        avisar_duplicado(self, "codigo", "expansion")

    def clean_codigo(self):
        return validar_codigo_expansion(self.cleaned_data["codigo"])

    def clean_nombre(self):
        return validar_texto(self.cleaned_data.get("nombre"), "El nombre")

    def clean_fecha_lanzamiento(self):
        return validar_fecha_lanzamiento(self.cleaned_data.get("fecha_lanzamiento"))


class CategoriaForm(FormularioModelo):
    class Meta:
        model = Categoria
        fields = ("nombre", "descripcion")

    descripcion = forms.CharField(
        required=False, max_length=TEXTO_LARGO_MAXIMO, label="Descripción", widget=forms.Textarea(attrs={"rows": 3})
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        avisar_duplicado(self, "nombre", "categoria")

    def clean_nombre(self):
        nombre = validar_texto(self.cleaned_data.get("nombre"), "El nombre")
        repetida = Categoria.objects.filter(nombre__iexact=nombre).exclude(pk=self.instance.pk).exists()
        if repetida:
            raise forms.ValidationError("Ya existe una categoría con ese nombre.")
        return nombre


class StockCartaForm(Formulario):
    """Agrega un estado nuevo a una carta, con su precio y stock inicial."""

    estado = forms.ChoiceField(choices=StockCarta.Estado.choices)
    precio = forms.IntegerField(min_value=1, max_value=PRECIO_MAXIMO, label="Precio (IVA incluido)")
    stock_inicial = forms.IntegerField(min_value=0, max_value=CANTIDAD_MAXIMA, initial=0, label="Stock inicial")

    def __init__(self, *args, carta, **kwargs):
        self.carta = carta
        super().__init__(*args, **kwargs)
        # Solo los estados que la carta aún no tiene
        existentes = set(StockCarta.objects.filter(carta=carta).values_list("estado", flat=True))
        self.fields["estado"].choices = [
            (valor, nombre) for valor, nombre in StockCarta.Estado.choices if valor not in existentes
        ]

    def clean(self):
        datos = super().clean()
        if StockCarta.objects.filter(carta=self.carta, estado=datos.get("estado")).exists():
            raise forms.ValidationError("Esta carta ya tiene ese estado registrado.")
        return datos


class PrecioForm(Formulario):
    precio = forms.IntegerField(min_value=1, max_value=PRECIO_MAXIMO, label="Precio")


class AperturaForm(FormularioModelo):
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


class CartaAperturaForm(Formulario):
    validaciones_navegador = {"codigo": "codigo-carta"}

    """Una fila de cartas obtenidas en una apertura (cartas en inglés)."""

    codigo = forms.CharField(max_length=20, label="Código")
    variante = forms.ChoiceField(choices=Carta.Variante.choices, initial=Carta.Variante.NORMAL)
    estado = forms.ChoiceField(choices=StockCarta.Estado.choices, initial=StockCarta.Estado.NM)
    cantidad = forms.IntegerField(min_value=1, max_value=CANTIDAD_MAXIMA)
    precio = forms.IntegerField(min_value=1, max_value=PRECIO_MAXIMO, required=False, help_text="Solo si el estado aún no existe")

    def clean_codigo(self):
        return validar_codigo_carta(self.cleaned_data.get("codigo"))

    def clean(self):
        datos = super().clean()
        codigo = datos.get("codigo", "").strip().upper()
        if not codigo or not datos.get("variante") or not datos.get("estado"):
            return datos

        carta = Carta.objects.filter(codigo=codigo, variante=datos["variante"], activo=True).first()
        if carta is None:
            raise forms.ValidationError(f"La carta {codigo} ({datos['variante']}) no existe. Créela primero.")

        datos["carta"] = carta
        datos["stock_carta"] = StockCarta.objects.filter(carta=carta, estado=datos["estado"]).first()
        if datos["stock_carta"] is None and not datos.get("precio"):
            self.add_error("precio", f"{codigo} no tiene el estado {datos['estado']}: indique su precio.")
        return datos


# 5 filas a la vista; el botón «Agregar fila» suma más (hasta 60)
CartasAperturaFormSet = forms.formset_factory(CartaAperturaForm, extra=5, max_num=60, absolute_max=60)


class ImportarForm(Formulario):
    archivo = forms.FileField(
        label="Archivo Excel (.xlsx)",
        validators=[FileExtensionValidator(["xlsx"], "Solo se aceptan archivos .xlsx.")],
    )

    def clean_archivo(self):
        archivo = self.cleaned_data["archivo"]
        if archivo.size > 5 * 1024 * 1024:
            raise forms.ValidationError("El archivo no puede superar los 5 MB.")
        return archivo


class EntradaVariosArchivos(forms.FileInput):
    allow_multiple_selected = True


class VariosArchivosField(forms.FileField):
    """Campo que acepta varios archivos a la vez (Django revisa cada uno como un FileField)."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("widget", EntradaVariosArchivos(attrs={"multiple": True}))
        super().__init__(*args, **kwargs)

    def clean(self, data, initial=None):
        revisar = super().clean
        if isinstance(data, (list, tuple)):
            return [revisar(archivo, initial) for archivo in data]
        return [revisar(data, initial)]


MAX_ARCHIVOS_SUBIDA = 100  # Django no acepta más archivos por envío (DATA_UPLOAD_MAX_NUMBER_FILES)


class ImagenesCartasForm(Formulario):
    archivos = VariosArchivosField(
        label="Imágenes o archivo .zip",
        help_text=f"JPG, PNG o WEBP (máximo 5 MB cada una) o un .zip con todas. Más de {MAX_ARCHIVOS_SUBIDA} imágenes: usa un .zip.",
    )

    def clean_archivos(self):
        archivos = self.cleaned_data["archivos"]
        for archivo in archivos:
            nombre = archivo.name.lower()
            if nombre.endswith(".zip"):
                if archivo.size > MAX_ZIP_BYTES:
                    raise forms.ValidationError(f"«{archivo.name}» supera los {MAX_ZIP_BYTES // (1024 * 1024)} MB: súbelo en partes.")
            elif not any(nombre.endswith(formato) for formato in FORMATOS):
                raise forms.ValidationError(f"«{archivo.name}» no es una imagen JPG, PNG o WEBP ni un .zip.")
        return archivos


class MovimientoForm(Formulario):
    """Entrada, salida o (solo administrador) ajuste de stock desde el inventario."""

    tipo = forms.ChoiceField()
    cantidad = forms.IntegerField(
        min_value=0, max_value=CANTIDAD_MAXIMA, help_text="En un ajuste, escriba el stock real contado."
    )
    causa = forms.ChoiceField(
        choices=[("", "—")] + MovimientoStock.Causa.choices, required=False,
        label="Causa de la salida", help_text="Obligatoria en las salidas (para el reporte de mermas).",
    )
    costo_unitario = forms.IntegerField(
        min_value=1, max_value=PRECIO_MAXIMO, required=False, label="Costo por unidad ($)",
        help_text="Opcional, solo en entradas: actualiza el costo promedio. La mercadería de proveedores "
                  "se ingresa mejor con una recepción.",
    )
    motivo = forms.CharField(max_length=255, help_text="Ej: carta dañada al exhibirla, conteo físico, devolución.")

    def clean_motivo(self):
        return validar_texto(self.cleaned_data.get("motivo"), "El motivo", minimo=3)

    def __init__(self, *args, permitir_ajuste=False, **kwargs):
        super().__init__(*args, **kwargs)
        Tipo = MovimientoStock.Tipo
        opciones = [(Tipo.ENTRADA, Tipo.ENTRADA.label), (Tipo.SALIDA, Tipo.SALIDA.label)]
        if permitir_ajuste:
            opciones.append((Tipo.AJUSTE, Tipo.AJUSTE.label))
            # El costo solo se pide en las entradas (el navegador lo oculta en salidas y ajustes)
            self.fields["costo_unitario"].widget.attrs["data-mostrar-si"] = f"tipo={Tipo.ENTRADA}"
        else:
            del self.fields["costo_unitario"]  # los costos los maneja el administrador
        self.fields["tipo"].choices = opciones
        # La causa solo se pide en las salidas
        self.fields["causa"].widget.attrs["data-mostrar-si"] = f"tipo={Tipo.SALIDA}"

    def clean(self):
        datos = super().clean()
        tipo = datos.get("tipo")
        if tipo != MovimientoStock.Tipo.AJUSTE and datos.get("cantidad") == 0:
            self.add_error("cantidad", "La cantidad debe ser mayor a 0.")
        if tipo == MovimientoStock.Tipo.SALIDA and not datos.get("causa"):
            self.add_error("causa", "Indica por qué sale la mercadería.")
        if tipo != MovimientoStock.Tipo.SALIDA:
            datos["causa"] = ""
        if tipo != MovimientoStock.Tipo.ENTRADA:
            datos["costo_unitario"] = None
        return datos


# --- Proveedores y recepciones ---


class ProveedorForm(FormularioModelo):
    validaciones_navegador = {"telefono": "telefono"}

    class Meta:
        model = Proveedor
        fields = ("nombre", "rut", "contacto", "telefono", "email", "notas")
        labels = {"rut": "RUT"}

    notas = forms.CharField(required=False, max_length=TEXTO_LARGO_MAXIMO, widget=forms.Textarea(attrs={"rows": 3}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        avisar_duplicado(self, "rut", "proveedor")
        # Con recepciones el RUT queda fijo: sus facturas se emitieron con ese RUT. Antes se puede corregir.
        # Un campo deshabilitado no toma lo que llegue en el formulario: Django conserva el valor guardado.
        if self.instance.pk and self.instance.recepciones.exists():
            self.fields["rut"].disabled = True
            self.fields["rut"].help_text = (
                "No se puede cambiar: ya tiene recepciones registradas con este RUT. "
                "Si cambió la empresa, crea un proveedor nuevo y desactiva este."
            )
        # El prefijo del país va fuera del número; en Chile acepta fijo o celular
        self.fields["telefono"] = TelefonoField(
            required=False, solo_celular=False, label="Teléfono",
            help_text="Elige el país y escribe el número sin el prefijo. En Chile, 9 dígitos (fijo 2 2345 6789 o celular 9 1234 5678).",
        )

    def clean_nombre(self):
        return validar_texto(self.cleaned_data.get("nombre"), "El nombre")

    def clean_contacto(self):
        return validar_nombre_persona(self.cleaned_data.get("contacto"), "El nombre del contacto")

    def clean_telefono(self):
        return self.cleaned_data.get("telefono") or ""  # TelefonoField ya lo validó (fijo o celular)

    def clean_rut(self):
        rut = normalizar_rut(self.cleaned_data.get("rut"))
        if Proveedor.objects.filter(rut=rut).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("Ya existe un proveedor con ese RUT.")
        return rut


class RecepcionForm(Formulario):
    validaciones_navegador = {"fecha_documento": "fecha-no-futura"}

    proveedor = forms.ModelChoiceField(queryset=Proveedor.objects.filter(activo=True))
    documento = forms.CharField(max_length=50, label="N° de factura o guía")
    fecha_documento = forms.DateField(
        label="Fecha del documento", widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
    )
    observacion = forms.CharField(max_length=255, required=False, label="Observación")

    def clean_documento(self):
        return validar_documento(self.cleaned_data.get("documento"))

    def clean_fecha_documento(self):
        fecha = self.cleaned_data["fecha_documento"]
        if fecha > timezone.localdate():
            raise forms.ValidationError("La fecha del documento no puede ser futura.")
        return fecha


class SelectConCosto(forms.Select):
    """Lista de productos que lleva en cada opción su costo conocido (data-costo, ver ultimos_costos), para que
    el navegador lo proponga en «Costo por unidad» al elegir el producto (se puede cambiar)."""

    def __init__(self, *args, costos=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.costos = costos or {}

    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        opcion = super().create_option(name, value, label, selected, index, subindex, attrs)
        costo = self.costos.get(getattr(value, "value", value))
        if costo:
            opcion["attrs"]["data-costo"] = costo
        return opcion


def ultimos_costos():
    """{producto_id: costo que se propone en la recepción}.

    El último costo por unidad pagado a un proveedor; si el producto nunca llegó por una recepción, su costo
    promedio (entradas con costo). Sin ningún costo registrado no se propone nada.
    """
    costos = dict(Producto.objects.filter(costo_promedio__gt=0).values_list("pk", "costo_promedio"))
    ultimos = {}
    for producto_id, costo in DetalleRecepcion.objects.order_by("-recepcion__fecha", "-pk").values_list(
        "producto_id", "costo_unitario"
    ):
        ultimos.setdefault(producto_id, costo)
    costos.update(ultimos)
    return costos


class LineaRecepcionForm(Formulario):
    producto = forms.ModelChoiceField(queryset=Producto.objects.none(), required=False)
    cantidad = forms.IntegerField(min_value=1, max_value=CANTIDAD_MAXIMA, required=False)
    costo_unitario = forms.IntegerField(min_value=1, max_value=PRECIO_MAXIMO, required=False,
                                        label="Costo neto por unidad ($, sin IVA)")

    def __init__(self, *args, costos=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["producto"].queryset = productos_de_tienda().filter(activo=True).order_by("nombre")
        self.fields["producto"].widget = SelectConCosto(
            choices=self.fields["producto"].choices, costos=costos, attrs={"data-rellena": "costo_unitario"}
        )

    def clean(self):
        datos = super().clean()
        llenos = [datos.get(campo) not in (None, "") for campo in ("producto", "cantidad", "costo_unitario")]
        if any(llenos) and not all(llenos):
            raise forms.ValidationError("Completa producto, cantidad y costo en cada línea que uses.")
        return datos


# 5 filas a la vista; el botón «Agregar fila» suma más (hasta 60)
LineasRecepcionFormSet = forms.formset_factory(LineaRecepcionForm, extra=5, max_num=60, absolute_max=60)
