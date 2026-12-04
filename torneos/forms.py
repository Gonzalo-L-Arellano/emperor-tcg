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


class TorneoForm(FormularioModelo):
    validaciones_navegador = {"fecha_hora": "fecha-futura"}

    """Datos del torneo + valor de inscripción + reparto de premios (porcentaje por posición)."""

    precio = forms.IntegerField(min_value=1, max_value=PRECIO_MAXIMO, label="Valor de inscripción ($)")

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
        reparto = {}
        if self.instance.pk:
            self.fields["precio"].initial = self.instance.precio_inscripcion
            reparto = dict(self.instance.reparto.values_list("posicion", "porcentaje"))
        for posicion in range(1, POSICIONES_REPARTO + 1):
            self.fields[f"reparto_{posicion}"] = forms.IntegerField(
                min_value=0, max_value=100, required=False, label=f"% para el {posicion}° lugar",
                initial=reparto.get(posicion),
            )

    def clean_nombre(self):
        return validar_texto(self.cleaned_data.get("nombre"), "El nombre", minimo=3)

    def clean_formato(self):
        return validar_texto(self.cleaned_data.get("formato"), "El formato")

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
    usuario = forms.CharField(
        max_length=150, required=False, label="Usuario del jugador",
        help_text="Si el jugador tiene cuenta. Si no, escriba su nombre abajo.",
    )
    nombre_jugador = forms.CharField(max_length=150, required=False, label="Nombre del jugador (sin cuenta)")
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
        if not datos.get("usuario") and not datos.get("nombre_jugador", "").strip() and not self.has_error("usuario"):
            raise forms.ValidationError("Indique el usuario del jugador o su nombre.")
        return datos


class SuspenderForm(Formulario):
    motivo = forms.CharField(max_length=255, label="Motivo de la suspensión")

    def clean_motivo(self):
        return validar_texto(self.cleaned_data.get("motivo"), "El motivo", minimo=3)
