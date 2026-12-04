"""
Inventario de Emperor TCG: producto sellado y cartas sueltas.

IMPORTANTE: el stock y el precio de las cartas NO se modifican directamente.
Se usan las funciones de inventario/stock.py, que dejan registro y evitan
errores cuando dos ventas ocurren al mismo tiempo.
"""

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone


class Expansion(models.Model):
    """Set o expansión del juego. Ej: GD01, ST01.

    Una expansión está BLOQUEADA si el administrador la desactivó (por ejemplo, se anuló) o si su
    fecha de lanzamiento aún no llega («Próximamente»). Sus cartas y productos siguen en el inventario
    (se puede recibir mercadería y cargar cartas de una expansión «Próximamente»), pero no se venden
    en la tienda, el carrito, el POS ni como premio de torneo. Ver q_expansion_vendible().
    """

    codigo = models.CharField(max_length=20, unique=True, help_text="Ej: GD01")
    nombre = models.CharField(max_length=150)
    fecha_lanzamiento = models.DateField(
        null=True, blank=True, help_text="Hasta esta fecha sus cartas y productos no se venden («Próximamente»)"
    )
    activa = models.BooleanField(
        default=True, help_text="Desactivada: sus cartas y productos quedan bloqueados para la venta"
    )

    class Meta:
        verbose_name = "Expansión"
        verbose_name_plural = "Expansiones"
        ordering = ["-fecha_lanzamiento", "codigo"]

    def __str__(self):
        return f"{self.codigo} - {self.nombre}"

    @property
    def proximamente(self):
        return self.fecha_lanzamiento is not None and self.fecha_lanzamiento > timezone.localdate()

    @property
    def bloqueada(self):
        return not self.activa or self.proximamente

    @property
    def estado(self):
        """Texto para mostrar: «Desactivada», «Próximamente» o «Activa»."""
        if not self.activa:
            return "Desactivada"
        return "Próximamente" if self.proximamente else "Activa"


def q_expansion_vendible(prefijo=""):
    """Condición (Q) de una expansión que ya se puede vender: activa y con su fecha de lanzamiento cumplida.

    `prefijo` es el camino hasta la expansión, por ejemplo "expansion__" desde Carta o Producto.
    """
    hoy = timezone.localdate()
    return Q(**{f"{prefijo}activa": True}) & (
        Q(**{f"{prefijo}fecha_lanzamiento__isnull": True}) | Q(**{f"{prefijo}fecha_lanzamiento__lte": hoy})
    )


class Categoria(models.Model):
    """Tipo de producto sellado o accesorio. Ej: Booster Box, Starter Deck, Fundas."""

    nombre = models.CharField(max_length=100, unique=True)
    descripcion = models.TextField(blank=True)
    activo = models.BooleanField(default=True)

    class Meta:
        verbose_name = "Categoría"
        verbose_name_plural = "Categorías"
        ordering = ["nombre"]

    def __str__(self):
        return self.nombre


class Producto(models.Model):
    """Producto sellado o accesorio, con stock por unidades."""

    # null=True para que dos productos recién creados no choquen por un SKU vacío ("")
    sku = models.CharField(max_length=20, unique=True, null=True, blank=True, editable=False)
    nombre = models.CharField(max_length=250)
    categoria = models.ForeignKey(Categoria, on_delete=models.PROTECT, related_name="productos")
    expansion = models.ForeignKey(
        Expansion, on_delete=models.PROTECT, related_name="productos", null=True, blank=True
    )
    descripcion = models.TextField(blank=True)
    imagen = models.ImageField(upload_to="productos/", blank=True)
    precio = models.PositiveIntegerField(help_text="Precio en pesos, IVA incluido")
    stock = models.PositiveIntegerField(default=0, editable=False)
    costo_promedio = models.PositiveIntegerField(
        default=0, editable=False, help_text="Costo promedio ponderado por unidad (0 = sin costo registrado)"
    )
    codigo_barras = models.CharField(
        max_length=14, unique=True, null=True, blank=True, help_text="EAN/JAN del envase (8, 12, 13 o 14 dígitos)"
    )
    stock_minimo = models.PositiveIntegerField(default=5, help_text="Bajo este número, alerta de stock bajo")
    stock_critico = models.PositiveIntegerField(default=2, help_text="Bajo este número, alerta crítica")
    activo = models.BooleanField(default=True)
    fecha_creacion = models.DateTimeField(auto_now_add=True)
    fecha_modificacion = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Producto"
        verbose_name_plural = "Productos"
        ordering = ["nombre"]
        constraints = [
            models.CheckConstraint(
                condition=Q(precio__gt=0), name="producto_precio_positivo"
            ),
            models.CheckConstraint(
                condition=Q(stock_critico__lte=models.F("stock_minimo")),
                name="producto_critico_menor_o_igual_minimo",
            ),
        ]

    def __str__(self):
        return f"{self.sku} - {self.nombre}"

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        # El SKU se arma con el id, que la base de datos nunca repite
        if not self.sku:
            self.sku = f"ET-{self.pk:04d}"
            Producto.objects.filter(pk=self.pk).update(sku=self.sku)

    @property
    def vendible(self):
        """Activo, de una categoría activa y de una expansión no bloqueada (ver productos_vendibles())."""
        expansion_bloqueada = self.expansion is not None and self.expansion.bloqueada
        return self.activo and self.categoria.activo and not expansion_bloqueada

    @property
    def motivo_bloqueo(self):
        """Por qué no se vende aunque esté activo (para mostrarlo en el inventario)."""
        if not self.categoria.activo:
            return "Categoría inactiva"
        if self.expansion is not None and self.expansion.bloqueada:
            return f"Expansión {self.expansion.estado.lower()}"
        return ""

    @property
    def estado_stock(self):
        """CRITICO, BAJO u OK según los umbrales del producto."""
        if self.stock <= self.stock_critico:
            return "CRITICO"
        if self.stock <= self.stock_minimo:
            return "BAJO"
        return "OK"


# Categoría interna que crea torneos para los productos de inscripción
CATEGORIA_INSCRIPCIONES = "Inscripciones de torneo"


def categorias_de_tienda():
    """Categorías que gestiona el dueño: excluye la categoría interna de inscripciones de torneos."""
    return Categoria.objects.exclude(nombre=CATEGORIA_INSCRIPCIONES)


def productos_de_tienda():
    """Productos reales de la tienda.

    Excluye los productos internos de inscripción que crea cada torneo (torneos.Torneo):
    su "stock" son cupos y no deben aparecer en el inventario, el POS ni el catálogo.
    """
    return Producto.objects.filter(torneo__isnull=True)


def productos_vendibles():
    """Producto sellado que se puede vender: activo, de una categoría activa y de una expansión no bloqueada
    (o sin expansión, como los accesorios). Usar en la tienda, el carrito, el POS y los premios de torneo."""
    return productos_de_tienda().filter(activo=True, categoria__activo=True).filter(
        Q(expansion__isnull=True) | q_expansion_vendible("expansion__")
    )


def cartas_vendibles():
    """Cartas que se pueden vender: activas, con la venta no pausada y de una expansión no bloqueada."""
    return Carta.objects.filter(Q(activo=True, en_venta=True) & q_expansion_vendible("expansion__"))


def stocks_vendibles():
    """Estados de carta (StockCarta) que se pueden vender: los de cartas_vendibles()."""
    return StockCarta.objects.filter(
        Q(carta__activo=True, carta__en_venta=True) & q_expansion_vendible("carta__expansion__")
    )


class Carta(models.Model):
    """Carta del juego (datos fijos). El stock y el precio van en StockCarta."""

    class Variante(models.TextChoices):
        NORMAL = "NORMAL", "Normal"
        PLUS = "PLUS", "Arte alternativo (+)"
        PLUS_PLUS = "PLUS_PLUS", "Arte alternativo dorado (++)"
        PROMO = "PROMO", "Promocional"

    class Rareza(models.TextChoices):
        COMUN = "C", "Común (C)"
        INFRECUENTE = "U", "Infrecuente (U)"
        RARA = "R", "Rara (R)"
        LEGEND_RARE = "LR", "Legend Rare (LR)"
        ESPECIAL = "SP", "Especial (SP)"

    class Tipo(models.TextChoices):
        UNIDAD = "UNIDAD", "Unidad"
        PILOTO = "PILOTO", "Piloto"
        COMANDO = "COMANDO", "Comando"
        BASE = "BASE", "Base"
        RECURSO = "RECURSO", "Recurso"

    class Color(models.TextChoices):
        AZUL = "AZUL", "Azul"
        VERDE = "VERDE", "Verde"
        ROJO = "ROJO", "Rojo"
        BLANCO = "BLANCO", "Blanco"
        MORADO = "MORADO", "Morado"

    codigo = models.CharField(max_length=20, help_text="Ej: GD01-001")
    variante = models.CharField(max_length=20, choices=Variante.choices, default=Variante.NORMAL)
    nombre = models.CharField(max_length=200)
    expansion = models.ForeignKey(Expansion, on_delete=models.PROTECT, related_name="cartas")
    rareza = models.CharField(max_length=5, choices=Rareza.choices)
    tipo = models.CharField(max_length=10, choices=Tipo.choices)
    color = models.CharField(max_length=10, choices=Color.choices, blank=True)
    imagen = models.ImageField(upload_to="cartas/", blank=True)
    activo = models.BooleanField(default=True)
    # Venta pausada (subió de precio, cambio de meta...): sigue en el inventario y se puede
    # publicar en «Se busca», pero no se vende en la tienda ni en el POS. Ver pausar_venta().
    en_venta = models.BooleanField(default=True)
    motivo_pausa = models.CharField(max_length=200, blank=True)
    fecha_pausa = models.DateTimeField(null=True, blank=True)
    pausada_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    fecha_creacion = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Carta"
        verbose_name_plural = "Cartas"
        ordering = ["codigo", "variante"]
        constraints = [
            models.UniqueConstraint(fields=["codigo", "variante"], name="carta_codigo_variante_unico"),
        ]

    @property
    def simbolo_variante(self):
        """Marca corta para etiquetas: "" (normal), "+", "++" o "P" (promo)."""
        return {"PLUS": "+", "PLUS_PLUS": "++", "PROMO": "P"}.get(self.variante, "")

    @property
    def vendible(self):
        return self.activo and self.en_venta and not self.expansion.bloqueada

    def pausar_venta(self, usuario, motivo=""):
        """Deja de venderse en la tienda y el POS (solo administrador). La lista de deseos espera."""
        self.en_venta = False
        self.motivo_pausa = motivo
        self.fecha_pausa = timezone.now()
        self.pausada_por = usuario
        self.save(update_fields=["en_venta", "motivo_pausa", "fecha_pausa", "pausada_por"])

    def reanudar_venta(self):
        """Vuelve a venderse. Si tiene stock, se avisa a quienes la tenían en su lista de deseos."""
        self.en_venta = True
        self.motivo_pausa = ""
        self.fecha_pausa = None
        self.pausada_por = None
        self.save(update_fields=["en_venta", "motivo_pausa", "fecha_pausa", "pausada_por"])

    def __str__(self):
        if self.variante == self.Variante.NORMAL:
            return f"{self.codigo} {self.nombre}"
        return f"{self.codigo} {self.nombre} [{self.get_variante_display()}]"


class StockCarta(models.Model):
    """Stock y precio de una carta en un estado. Ej: GD01-001 NM. La tienda solo trabaja cartas en inglés."""

    class Estado(models.TextChoices):
        NM = "NM", "Near Mint (NM)"
        LP = "LP", "Lightly Played (LP)"
        MP = "MP", "Moderately Played (MP)"
        HP = "HP", "Heavily Played (HP)"
        DANADA = "DMG", "Dañada (DMG)"

    carta = models.ForeignKey(Carta, on_delete=models.PROTECT, related_name="stocks")
    estado = models.CharField(max_length=3, choices=Estado.choices)
    precio = models.PositiveIntegerField(editable=False, help_text="Precio en pesos, IVA incluido")
    stock = models.PositiveIntegerField(default=0, editable=False)
    costo_promedio = models.PositiveIntegerField(
        default=0, editable=False, help_text="Costo promedio ponderado por unidad (0 = sin costo registrado)"
    )

    class Meta:
        verbose_name = "Stock de carta"
        verbose_name_plural = "Stock de cartas"
        ordering = ["carta__codigo", "estado"]
        constraints = [
            models.UniqueConstraint(fields=["carta", "estado"], name="stockcarta_carta_estado_unico"),
            models.CheckConstraint(condition=Q(precio__gt=0), name="stockcarta_precio_positivo"),
        ]
        permissions = [
            # Se asigna desde /admin/ a una persona de confianza (el administrador ya puede)
            ("imprimir_qr", "Puede imprimir códigos QR de precios"),
        ]

    def __str__(self):
        return f"{self.carta} - {self.estado}"


class HistorialPrecio(models.Model):
    """Registro de cada cambio de precio de una carta (los crea stock.cambiar_precio)."""

    stock_carta = models.ForeignKey(StockCarta, on_delete=models.CASCADE, related_name="historial_precios")
    precio_anterior = models.PositiveIntegerField()
    precio_nuevo = models.PositiveIntegerField()
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    fecha = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Cambio de precio"
        verbose_name_plural = "Historial de precios"
        ordering = ["-fecha"]

    def __str__(self):
        return f"{self.stock_carta}: ${self.precio_anterior} → ${self.precio_nuevo}"


class MovimientoStock(models.Model):
    """Registro de cada cambio de stock (los crea stock.registrar_movimiento / ajustar_stock).

    Apunta a un Producto o a un StockCarta, nunca a los dos.
    `cantidad` es el cambio con signo: positivo si entró, negativo si salió.
    """

    class Tipo(models.TextChoices):
        ENTRADA = "ENTRADA", "Entrada"
        SALIDA = "SALIDA", "Salida"
        AJUSTE = "AJUSTE", "Ajuste de inventario"
        VENTA = "VENTA", "Venta"
        ANULACION = "ANULACION", "Anulación de venta"
        APERTURA = "APERTURA", "Apertura de sellado"
        COMPRA_CLIENTE = "COMPRA_CLIENTE", "Compra a cliente"
        PREMIO_TORNEO = "PREMIO_TORNEO", "Premio de torneo"
        RECEPCION = "RECEPCION", "Recepción de proveedor"

    class Causa(models.TextChoices):
        """Por qué sale una unidad en una SALIDA manual (para el reporte de mermas)."""

        MERMA = "MERMA", "Merma o daño"
        PERDIDA = "PERDIDA", "Pérdida o robo"
        USO_INTERNO = "USO_INTERNO", "Uso interno o promoción"
        DEVOLUCION = "DEVOLUCION", "Devolución al proveedor"
        OTRA = "OTRA", "Otra"

    producto = models.ForeignKey(
        Producto, on_delete=models.PROTECT, related_name="movimientos", null=True, blank=True
    )
    stock_carta = models.ForeignKey(
        StockCarta, on_delete=models.PROTECT, related_name="movimientos", null=True, blank=True
    )
    tipo = models.CharField(max_length=20, choices=Tipo.choices)
    cantidad = models.IntegerField(help_text="Positivo: entra. Negativo: sale.")
    stock_anterior = models.PositiveIntegerField()
    stock_nuevo = models.PositiveIntegerField()
    motivo = models.CharField(max_length=255, blank=True)
    causa = models.CharField(max_length=20, choices=Causa.choices, blank=True, help_text="Solo en salidas manuales")
    costo_unitario = models.PositiveIntegerField(
        null=True, blank=True,
        help_text="Costo por unidad: el de compra en las entradas con costo, el promedio en las salidas",
    )
    referencia = models.CharField(max_length=50, blank=True, help_text="Ej: folio de venta o código de torneo")
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    fecha = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Movimiento de stock"
        verbose_name_plural = "Movimientos de stock"
        ordering = ["-fecha", "-id"]
        constraints = [
            # Exactamente uno de los dos: producto o stock de carta
            models.CheckConstraint(
                condition=(
                    Q(producto__isnull=False, stock_carta__isnull=True)
                    | Q(producto__isnull=True, stock_carta__isnull=False)
                ),
                name="movimiento_producto_o_carta",
            ),
        ]

    def __str__(self):
        return f"{self.get_tipo_display()} {self.cantidad:+d} - {self.item}"

    @property
    def item(self):
        return self.producto or self.stock_carta


class Apertura(models.Model):
    """Apertura de producto sellado para sacar cartas sueltas.

    La salida del producto y la entrada de cada carta son MovimientoStock con
    referencia = folio de la apertura (ej. AP-00001).
    """

    producto = models.ForeignKey(Producto, on_delete=models.PROTECT, related_name="aperturas")
    cantidad = models.PositiveIntegerField(help_text="Unidades del producto que se abrieron")
    observacion = models.CharField(max_length=255, blank=True)
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    fecha = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Apertura de sellado"
        verbose_name_plural = "Aperturas de sellado"
        ordering = ["-fecha", "-id"]
        constraints = [
            models.CheckConstraint(condition=Q(cantidad__gt=0), name="apertura_cantidad_positiva"),
        ]

    def __str__(self):
        return f"{self.folio} - {self.producto.nombre} x{self.cantidad}"

    @property
    def folio(self):
        return f"AP-{self.pk:05d}"

    def movimientos_cartas(self):
        """Entradas de cartas sueltas registradas para esta apertura."""
        return MovimientoStock.objects.filter(referencia=self.folio, stock_carta__isnull=False).select_related(
            "stock_carta__carta"
        )


# --- Proveedores y recepción de mercadería ---


class Proveedor(models.Model):
    """Distribuidor o tienda a la que se le compra producto sellado. No se borra: se desactiva."""

    nombre = models.CharField(max_length=150)
    rut = models.CharField(max_length=12, unique=True, help_text="Ej: 76.123.456-0")
    contacto = models.CharField(max_length=150, blank=True, help_text="Persona de contacto")
    telefono = models.CharField(max_length=20, blank=True)
    email = models.EmailField(blank=True)
    notas = models.TextField(blank=True)
    activo = models.BooleanField(default=True)

    class Meta:
        verbose_name = "Proveedor"
        verbose_name_plural = "Proveedores"
        ordering = ["nombre"]

    def __str__(self):
        return self.nombre


class Recepcion(models.Model):
    """Ingreso de mercadería de un proveedor, respaldado por su factura o guía.

    Se crea con inventario.recepciones.registrar_recepcion(): cada línea entra al stock
    (movimiento RECEPCION) con su costo, que actualiza el costo promedio del producto.
    No se edita ni se borra; una devolución se registra como SALIDA con causa «Devolución al proveedor».
    """

    proveedor = models.ForeignKey(Proveedor, on_delete=models.PROTECT, related_name="recepciones")
    documento = models.CharField(max_length=50, help_text="Número de factura o guía de despacho")
    fecha_documento = models.DateField()
    observacion = models.CharField(max_length=255, blank=True)
    total = models.PositiveIntegerField(default=0, help_text="Costo total de la recepción")
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    fecha = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Recepción de mercadería"
        verbose_name_plural = "Recepciones de mercadería"
        ordering = ["-fecha", "-id"]
        constraints = [
            # La misma factura de un proveedor no se puede ingresar dos veces
            models.UniqueConstraint(fields=["proveedor", "documento"], name="recepcion_documento_unico"),
        ]

    @property
    def folio(self):
        return f"R-{self.pk:06d}" if self.pk else ""

    def __str__(self):
        return f"{self.folio} · {self.proveedor} · {self.documento}"


class DetalleRecepcion(models.Model):
    recepcion = models.ForeignKey(Recepcion, on_delete=models.CASCADE, related_name="detalles")
    producto = models.ForeignKey(Producto, on_delete=models.PROTECT, related_name="recepciones")
    cantidad = models.PositiveIntegerField()
    costo_unitario = models.PositiveIntegerField(help_text="Costo por unidad, como en la factura")

    class Meta:
        verbose_name = "Detalle de recepción"
        verbose_name_plural = "Detalles de recepción"
        constraints = [
            models.CheckConstraint(condition=Q(cantidad__gt=0), name="detalle_recepcion_cantidad_positiva"),
            models.UniqueConstraint(fields=["recepcion", "producto"], name="detalle_recepcion_producto_unico"),
        ]

    @property
    def subtotal(self):
        return self.cantidad * self.costo_unitario
