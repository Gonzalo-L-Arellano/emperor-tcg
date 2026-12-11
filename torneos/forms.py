from django import forms

from config.formularios import Formulario, FormularioModelo
from config.validadores import (
    PRECIO_MAXIMO, TEXTO_LARGO_MAXIMO, validar_fecha_futura, validar_id_bandai, validar_nombre_persona, validar_texto,
)
from cuentas.models import Usuario
from inventario.models import productos_vendibles
from ventas.models import Venta

from .models import Torneo

POSICIONES_REPARTO = 8


FORMATOS = [("Estándar", "Estándar"), ("Sellado", "Sellado"), ("OTRO", "Otro")]


class TorneoForm(FormularioModelo):
    """Datos del torneo + valor de inscripción + reparto de premios (porcentaje por posición)."""

    validaciones_navegador = {"fecha_hora": "fecha-futura"}

    precio = forms.IntegerField(min_value=1, max_value=PRECIO_MAXIMO, label="Valor de inscripción ($)")
    # El formato se elige de una lista; «Otro» pide escribirlo. Se guarda el texto en Torneo.formato.
    formato = forms.ChoiceField(choices=FORMATOS, label="Formato", initial="Estándar")
    formato_otro = forms.CharField(
        max_length=100, required=False, label="¿Qué formato?", help_text="Solo si elegiste «Otro». Ej: Draft, Liga, Casual",
    )

    class Meta:
        model = Torneo
        fields = ("nombre", "fecha_hora", "formato", "descripcion", "cupos", "premio_producto", "sobres_por_jugador")
        widgets = {
            "fecha_hora": forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
            "descripcion": forms.Textarea(attrs={"rows": 3}),
        }
        labels = {"fecha_hora": "Fecha y hora"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["cupos"].min_value = 1
        self.fields["cupos"].widget.attrs["min"] = 1
        self.fields["premio_producto"].queryset = productos_vendibles()
        self.fields["nombre"].widget.attrs["data-minimo"] = 3
        self.fields["formato_otro"].widget.attrs["data-mostrar-si"] = "formato=OTRO"
        self.fields["cupos"].widget.attrs["data-calculo"] = "cupos"
        self.fields["sobres_por_jugador"].widget.attrs["data-calculo"] = "sobres"
        self.fields["precio"].widget.attrs["data-calculo"] = "precio"
        reparto = {}
        if self.instance.pk:
            self.fields["precio"].initial = self.instance.precio_inscripcion
            reparto = dict(self.instance.reparto.values_list("posicion", "porcentaje"))
            if self.instance.formato in ("Estándar", "Sellado"):
                self.initial["formato"] = self.instance.formato
            elif self.instance.formato:
                self.initial["formato"] = "OTRO"
                self.initial["formato_otro"] = self.instance.formato
        for posicion in range(1, POSICIONES_REPARTO + 1):
            self.fields[f"reparto_{posicion}"] = forms.IntegerField(
                min_value=0, max_value=100, required=False, label=f"% para el {posicion}° lugar",
                initial=reparto.get(posicion), widget=forms.NumberInput(attrs={"data-reparto": posicion}),
            )

    def clean_nombre(self):
        return validar_texto(self.cleaned_data.get("nombre"), "El nombre", minimo=3)

    def clean_formato_otro(self):
        return validar_texto(self.cleaned_data.get("formato_otro"), "El formato")

    def filas_reparto(self):
        return [self[f"reparto_{posicion}"] for posicion in range(1, POSICIONES_REPARTO + 1)]

    def clean_descripcion(self):
        descripcion = (self.cleaned_data.get("descripcion") or "").strip()
        if len(descripcion) > TEXTO_LARGO_MAXIMO:
            raise forms.ValidationError(f"Máximo {TEXTO_LARGO_MAXIMO} caracteres.")
        return descripcion

    def clean_cupos(self):
        cupos = self.cleaned_data["cupos"]
        if cupos < 1:
            raise forms.ValidationError("Debe haber al menos 1 cupo.")
        if cupos > 512:
            raise forms.ValidationError("Máximo 512 cupos.")
        return cupos

    def clean_sobres_por_jugador(self):
        sobres = self.cleaned_data.get("sobres_por_jugador")
        if sobres and sobres > 50:
            raise forms.ValidationError("Máximo 50 sobres por jugador.")
        return sobres

    def clean_fecha_hora(self):
        fecha = self.cleaned_data["fecha_hora"]
        # Al editar solo se exige si se cambió la fecha (un torneo puede editarse el mismo día).
        # Se compara al minuto: el formulario no muestra segundos.
        original = self.instance.fecha_hora if self.instance.pk else None
        if original is None or fecha.replace(second=0, microsecond=0) != original.replace(second=0, microsecond=0):
            validar_fecha_futura(fecha, "La fecha del torneo debe ser futura.")
        return fecha

    def porcentajes(self):
        return [self.cleaned_data.get(f"reparto_{posicion}") or 0 for posicion in range(1, POSICIONES_REPARTO + 1)]

    def clean(self):
        datos = super().clean()
        if datos.get("formato") == "OTRO":
            if not datos.get("formato_otro"):
                self.add_error("formato_otro", "Escribe el formato.")
            datos["formato"] = datos.get("formato_otro", "")
        porcentajes = [p for p in self.porcentajes() if p]
        if porcentajes and sum(porcentajes) != 100:
            raise forms.ValidationError(f"El reparto debe sumar 100% (suma {sum(porcentajes)}%).")
        if datos.get("sobres_por_jugador") and not datos.get("premio_producto"):
            self.add_error("premio_producto", "Elija el producto que se entrega como premio.")
        if datos.get("sobres_por_jugador") and not porcentajes:
            raise forms.ValidationError("Defina el reparto de premios por posición.")
        return datos

    def datos_torneo(self):
        return {campo: self.cleaned_data[campo] for campo in self.Meta.fields}


class InscribirForm(Formulario):
    """Inscripción en la tienda. El jugador se busca por nombre o correo (static/js/buscar_cliente.js): si tiene
    cuenta se elige de la lista y se completan sus datos; si no, basta con escribir su nombre."""

    cliente = forms.ModelChoiceField(
        queryset=Usuario.objects.filter(rol=Usuario.Rol.CLIENTE, is_active=True), required=False, widget=forms.HiddenInput,
    )
    usuario = forms.CharField(max_length=150, required=False, widget=forms.HiddenInput)  # alternativa: nombre de usuario
    nombre_jugador = forms.CharField(
        max_length=150, required=False, label="Jugador",
        help_text="Escribe el nombre o correo: si tiene cuenta, elígelo de la lista y se completan sus datos.",
    )
    id_bandai = forms.CharField(
        max_length=30, required=False, label="ID de Bandai (opcional)", validators=[validar_id_bandai]
    )
    medio_pago = forms.ChoiceField(
        choices=[(valor, nombre) for valor, nombre in Venta.MedioPago.choices if valor != Venta.MedioPago.WEBPAY]
    )

    def clean_nombre_jugador(self):
        return validar_nombre_persona(self.cleaned_data.get("nombre_jugador"), "El nombre del jugador")

    def clean_usuario(self):
        nombre = self.cleaned_data["usuario"].strip()
        if not nombre:
            return None
        jugador = Usuario.objects.filter(username__iexact=nombre, is_active=True).first()
        if jugador is None:
            raise forms.ValidationError(f"No existe el usuario '{nombre}'.")
        return jugador

    def clean(self):
        datos = super().clean()
        if datos.get("cliente"):
            datos["usuario"] = datos["cliente"]  # con cuenta: el nombre sale de la cuenta
            datos["nombre_jugador"] = ""
        if not datos.get("usuario") and not datos.get("nombre_jugador", "").strip() and not self.has_error("usuario"):
            raise forms.ValidationError("Indica el jugador: búscalo por su nombre o escribe su nombre si no tiene cuenta.")
        return datos


MOTIVOS_SUSPENSION = [
    ("Pocos inscritos", "Pocos inscritos"),
    ("Problema con el local", "Problema con el local (luz, espacio, arriendo)"),
    ("Cambio de fecha", "Se cambia de fecha"),
    ("Falta de premios", "No llegaron los premios"),
    ("Fuerza mayor", "Fuerza mayor (clima, emergencia)"),
    ("OTRO", "Otro"),
]


class SuspenderForm(Formulario):
    motivo = forms.ChoiceField(choices=[("", "Elige un motivo")] + MOTIVOS_SUSPENSION, label="Motivo de la suspensión")
    detalle = forms.CharField(
        max_length=200, required=False, label="Detalle",
        help_text="Obligatorio si el motivo es «Otro». Los jugadores lo verán en la página del torneo.",
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    def clean_detalle(self):
        return validar_texto(self.cleaned_data.get("detalle"), "El detalle", minimo=3)

    def clean(self):
        datos = super().clean()
        if datos.get("motivo") == "OTRO" and not datos.get("detalle"):
            self.add_error("detalle", "Explica el motivo.")
        return datos

    def texto_motivo(self):
        """Texto que se guarda: «Pocos inscritos», «Pocos inscritos: …» o, con «Otro», solo el detalle."""
        motivo, detalle = self.cleaned_data["motivo"], self.cleaned_data.get("detalle", "")
        if motivo == "OTRO":
            return detalle
        return f"{motivo}: {detalle}" if detalle else motivo
