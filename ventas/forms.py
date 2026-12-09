from django import forms

from config.formularios import Formulario
from config.validadores import CANTIDAD_MAXIMA, MONTO_CAJA_MAXIMO, validar_nombre_persona, validar_texto
from cuentas.models import Usuario

from .models import MovimientoCaja, Venta
from .servicios import medios_de_reembolso


class AgregarForm(Formulario):
    """Agregar un producto o carta al carrito del POS."""

    tipo = forms.ChoiceField(choices=[("producto", "Producto"), ("carta", "Carta")], widget=forms.HiddenInput)
    item_id = forms.IntegerField(min_value=1, widget=forms.HiddenInput)
    cantidad = forms.IntegerField(min_value=1, max_value=CANTIDAD_MAXIMA, initial=1)


class ConfirmarVentaForm(Formulario):
    medio_pago = forms.ChoiceField(
        choices=[(valor, nombre) for valor, nombre in Venta.MedioPago.choices if valor != Venta.MedioPago.WEBPAY],
        label="Medio de pago", widget=forms.RadioSelect, initial=Venta.MedioPago.EFECTIVO,
    )
    descuento = forms.IntegerField(min_value=0, max_value=MONTO_CAJA_MAXIMO, initial=0, label="Descuento ($)")
    efectivo_recibido = forms.IntegerField(
        min_value=0, max_value=MONTO_CAJA_MAXIMO, required=False, label="Paga con ($)",
        help_text="En efectivo: con cuánto paga el cliente, para calcular el vuelto (opcional)",
    )
    # El cliente se elige con el buscador (static/js/buscar_cliente.js); sin cuenta basta con el nombre
    cliente = forms.ModelChoiceField(
        queryset=Usuario.objects.filter(rol=Usuario.Rol.CLIENTE, is_active=True), required=False,
        widget=forms.HiddenInput,
    )
    cliente_nombre = forms.CharField(max_length=150, required=False, label="Cliente (opcional)")

    def clean_cliente_nombre(self):
        return validar_nombre_persona(self.cleaned_data.get("cliente_nombre"), "El nombre del cliente")

    def clean(self):
        datos = super().clean()
        if datos.get("medio_pago") != Venta.MedioPago.EFECTIVO:
            datos["efectivo_recibido"] = None
        if datos.get("cliente"):
            datos["cliente_nombre"] = ""  # con cuenta, el nombre sale de la cuenta
        return datos


class AnularVentaForm(Formulario):
    motivo = forms.CharField(max_length=255, label="Motivo de la anulación")
    devolucion = forms.ChoiceField(
        label="¿Cómo se devuelve el dinero?", required=False,
        help_text="En efectivo sale de la caja de hoy. «Registrar después» la deja pendiente en Reembolsos.",
    )

    def __init__(self, *args, venta, **kwargs):
        super().__init__(*args, **kwargs)
        if venta.estado == Venta.Estado.PAGADA:
            medios = medios_de_reembolso(venta)
            self.fields["devolucion"].choices = [(medio.value, medio.label) for medio in medios] + [
                ("", "Registrar después (queda pendiente en Reembolsos)")
            ]
            # En el local se devuelve en el momento por el mismo medio; en la web, después
            self.fields["devolucion"].initial = medios[0].value if venta.canal == Venta.Canal.POS else ""
        else:
            del self.fields["devolucion"]  # pendiente de pago: no se cobró, no hay nada que devolver

    def clean_motivo(self):
        return validar_texto(self.cleaned_data.get("motivo"), "El motivo", minimo=3)


class AbrirCajaForm(Formulario):
    efectivo_inicial = forms.IntegerField(
        min_value=0, max_value=MONTO_CAJA_MAXIMO, label="Efectivo inicial ($)",
        help_text="Con cuánto efectivo parte la caja (sencillo para dar vuelto)",
    )
    observacion = forms.CharField(max_length=255, required=False, label="Observación (opcional)")

    def clean_observacion(self):
        return validar_texto(self.cleaned_data.get("observacion"), "La observación", minimo=3)


class MovimientoCajaForm(Formulario):
    """Ingreso o retiro de efectivo. El tipo lo da la página (botón «Registrar ingreso» o «Registrar retiro»)."""

    motivo = forms.ChoiceField(label="Motivo")
    monto = forms.IntegerField(min_value=1, max_value=MONTO_CAJA_MAXIMO, label="Monto ($)")
    detalle = forms.CharField(
        max_length=255, required=False, label="Detalle",
        help_text="Quién, para qué o número de boleta. Obligatorio si el motivo es «Otro».",
    )

    def __init__(self, *args, tipo, **kwargs):
        super().__init__(*args, **kwargs)
        self.tipo = tipo
        motivos = MovimientoCaja.MOTIVOS_POR_TIPO[tipo]
        self.fields["motivo"].choices = [(motivo.value, motivo.label) for motivo in motivos]

    def clean_detalle(self):
        return validar_texto(self.cleaned_data.get("detalle"), "El detalle", minimo=3)

    def clean(self):
        datos = super().clean()
        if datos.get("motivo") in MovimientoCaja.MOTIVOS_OTRO and not datos.get("detalle"):
            self.add_error("detalle", "Explica el motivo.")
        return datos


class CierreCajaForm(Formulario):
    efectivo_contado = forms.IntegerField(min_value=0, max_value=MONTO_CAJA_MAXIMO, label="Efectivo contado ($)",
                                          help_text="Todo el efectivo que hay en la caja ahora (viene con lo esperado: corrígelo si contaste otra cosa)")
    observacion = forms.CharField(max_length=255, required=False, label="Observación",
                                  help_text="Obligatoria si hay diferencia")

    def clean_observacion(self):
        return validar_texto(self.cleaned_data.get("observacion"), "La observación", minimo=3)


class ReembolsoForm(Formulario):
    medio = forms.ChoiceField(label="Devuelto por")

    def __init__(self, *args, venta, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["medio"].choices = [(medio.value, medio.label) for medio in medios_de_reembolso(venta)]
