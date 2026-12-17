"""
Carga datos de demostración en una base de datos VACÍA (para probar y para la presentación).

    python manage.py migrate
    python manage.py cargar_datos_demo

Usa el catálogo REAL de Gundam Card Game (inventario/catalogo.py): las 294 cartas de GD01 Newtype
Rising y GD02 Dual Impact (227 + arte alternativo) con su código, nombre, rareza, tipo y color oficiales,
precio de mercado en pesos, y el producto sellado con sus nombres reales.
Sobre eso arma una historia coherente: la tienda cargó su stock hace INICIO días y desde ahí hay
cambios de precio (gráficos), compras a clientes (costo promedio), recepción de proveedor, ventas del
último mes (local y web), caja de cada día (apertura, retiros o depósitos y cierre; uno con diferencia),
torneos con inscritos, cartas buscadas y listas de deseos. La caja de hoy queda ABIERTA para el POS.
Clientes inventados (clave Demo12345) con correos @example.com, que nunca llegan a nadie.
No envía correos. Si la base ya tiene usuarios, no hace nada (para no mezclar con datos reales).
"""

import random
from datetime import datetime, time, timedelta

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from compras.models import CartaBuscada, Cita, Compra, ItemCita
from compras.servicios import registrar_compra
from cuentas.models import Usuario
from inventario.catalogo import (
    EXPANSIONES, SELLADO, copias_lp, leer_catalogo, precio_en_pesos, precio_lp, stock_inicial,
)
from inventario.models import (
    Apertura, Carta, Categoria, Expansion, HistorialPrecio, MovimientoStock, Producto, Proveedor, Recepcion, StockCarta,
)
from inventario.recepciones import registrar_recepcion
from inventario.stock import cambiar_precio, registrar_movimiento
from tienda.deseos import agregar_deseo
from torneos.models import Inscripcion, Torneo
from torneos.servicios import crear_torneo, guardar_reparto, inscribir_en_tienda
from ventas.caja import cerrar_caja, registrar_movimiento_caja, resumen_del_dia
from ventas.models import AperturaCaja, CierreCaja, MovimientoCaja, Venta
from ventas.servicios import (
    anular_venta, confirmar_pago, crear_venta, crear_venta_pendiente, marcar_entregada, marcar_lista_para_retiro,
)

CLAVE = "Demo12345"
Tipo = MovimientoStock.Tipo
NORMAL = Carta.Variante.NORMAL
FONDO_CAJA = 30000
INICIO = 120  # hace cuántos días la tienda cargó su stock en el sistema

# Precio NM a lo largo del tiempo, para el gráfico: [(hace cuántos días, precio)], del más antiguo al más nuevo.
# El primero es el precio con que se cargó la carta; None es el precio de hoy (el del catálogo). LP sigue al NM.
PRECIOS_HISTORICOS = {
    "GD02-054": [(INICIO, 22990), (90, 24990), (55, 27990), (18, None)],  # Gundam Barbatos 1st Form
    "GD01-044": [(INICIO, 19990), (70, 24990), (25, None)],  # Kshatriya
    "GD01-066": [(INICIO, 25990), (60, 23990), (12, None)],  # Justice Gundam (baja)
    "GD01-024": [(INICIO, 12990), (80, 14990), (40, 16990), (9, None)],  # Wing Gundam Zero
    "GD01-003": [(INICIO, 9990), (45, None)],  # Unicorn Gundam 02 Banshee
    "GD01-001": [(INICIO, 4990), (75, 3990), (30, None)],  # Gundam (baja)
    "GD02-129": [(INICIO, 3990), (50, 5990), (14, None)],  # Argama
    "GD01-006": [(INICIO, 2990), (35, None)],  # Delta Plus
}
AGOTADAS = {"GD01-024", "GD02-002"}  # Wing Gundam Zero y Gundam Epyon: para probar la lista de deseos
# código, cuántas se buscan, % del precio que se paga, días que sigue publicada
BUSCADAS = [("GD02-054", 4, 70, 10), ("GD01-044", 3, 75, 6), ("GD01-024", 2, 70, 3)]

CLIENTES = [
    ("Diego", "Muñoz", "Tapia"), ("Camila", "Fuentes", "Reyes"), ("Matías", "Pérez", "Castro"),
    ("Fernanda", "Díaz", "Rojas"), ("Tomás", "Vega", "Silva"), ("Benjamín", "Contreras", "Araya"),
    ("Javiera", "Morales", "Pizarro"), ("Sebastián", "González", "Vargas"), ("Vicente", "Carrasco", "Núñez"),
    ("Martina", "Espinoza", "Toro"), ("Joaquín", "Sepúlveda", "Lagos"), ("Felipe", "Bravo", "Cortés"),
]


def correo_de(nombre, apellido):
    """diego.munoz@example.com (example.com es un dominio reservado: los correos no llegan a nadie)."""
    texto = f"{nombre}.{apellido}".lower()
    for con, sin in zip("áéíóúñü", "aeiounu"):
        texto = texto.replace(con, sin)
    return f"{texto}@example.com"


def momento(dias, hora=None, minuto=None):
    """Fecha y hora de hace `dias` días; sin hora, una al azar en horario de tienda (11:00 a 19:59)."""
    dia = timezone.localdate() - timedelta(days=dias)
    hora = random.randint(11, 19) if hora is None else hora
    minuto = random.randint(0, 59) if minuto is None else minuto
    return timezone.make_aware(datetime.combine(dia, time(hora, minuto)))


def ultimo_movimiento():
    return MovimientoStock.objects.order_by("-id").values_list("id", flat=True).first() or 0


def fechar_movimientos(desde_id, fecha):
    """Las fechas son automáticas: para armar la historia, los movimientos nuevos se mueven a `fecha`."""
    MovimientoStock.objects.filter(id__gt=desde_id).update(fecha=fecha)


class Command(BaseCommand):
    help = "Carga datos de demostración en una base de datos vacía."

    def handle(self, *args, **options):
        if Usuario.objects.exists():
            raise CommandError(
                "La base de datos ya tiene usuarios. Usa una base nueva: en el .env pon DB_NAME=demo.sqlite3, "
                "corre migrate y vuelve a intentarlo."
            )
        random.seed(2026)  # siempre los mismos datos
        backend_original = settings.EMAIL_BACKEND
        settings.EMAIL_BACKEND = "django.core.mail.backends.dummy.EmailBackend"  # la demo no manda correos
        try:
            with transaction.atomic():
                self.crear_usuarios()
                self.crear_inventario()
                self.aplicar_precios(hasta_dias=29)
                self.crear_compras_a_clientes()
                self.abrir_caja_de_hoy()  # sin caja abierta no se vende en el local
                self.crear_ventas()
                self.crear_torneos()
                self.cerrar_cajas_anteriores()
                self.movimientos_de_caja_de_hoy()
                self.agendar_visita()
                self.crear_deseos()
        finally:
            settings.EMAIL_BACKEND = backend_original
        self.stdout.write(self.style.SUCCESS(
            f"Datos de demostración cargados: {Carta.objects.count()} cartas del catálogo real. "
            f"Usuarios: admin, vendedor, cliente1 a cliente{len(CLIENTES)} (clave {CLAVE}). La caja de hoy quedó abierta."
        ))

    # --- Usuarios ---

    def crear_usuarios(self):
        self.admin = Usuario.objects.create_superuser(
            "admin", "emperortcgcontacto@gmail.com", CLAVE, first_name="Ignacio", last_name="Soto",
        )
        self.vendedor = Usuario.objects.create_user(
            "vendedor", "valentina.rojas@example.com", CLAVE, rol=Usuario.Rol.VENDEDOR, first_name="Valentina",
            last_name="Rojas", apellido_materno="Muñoz", telefono="+56987654321",
        )
        self.clientes = []
        for i, (nombre, paterno, materno) in enumerate(CLIENTES, start=1):
            cliente = Usuario.objects.create_user(
                f"cliente{i}", correo_de(nombre, paterno), CLAVE, first_name=nombre, last_name=paterno,
                apellido_materno=materno, email_verificado=True, telefono=f"+569123456{i:02d}",
            )
            # Los primeros llegaron cuando abrió la tienda; el resto se fue sumando
            dias = INICIO if i <= 5 else INICIO - i * 8
            Usuario.objects.filter(pk=cliente.pk).update(date_joined=momento(dias, 12, 0))
            self.clientes.append(cliente)

    # --- Inventario (catálogo real) ---

    def crear_inventario(self):
        expansiones = {
            codigo: Expansion.objects.create(codigo=codigo, nombre=nombre, fecha_lanzamiento=fecha)
            for codigo, nombre, fecha in EXPANSIONES
        }
        self.productos = {}
        for clave, nombre, categoria, expansion, precio, stock in SELLADO:
            desde = ultimo_movimiento()
            producto = Producto.objects.create(
                nombre=nombre, categoria=Categoria.objects.get_or_create(nombre=categoria)[0],
                expansion=expansiones.get(expansion), precio=precio,
            )
            # Costo aproximado del 65% del precio (como cargar_catalogo): da datos al margen y a las recepciones
            registrar_movimiento(producto, Tipo.ENTRADA, stock, self.admin, "Stock inicial",
                                 costo_unitario=int(round(precio * 0.65, -1)))
            fechar_movimientos(desde, momento(INICIO, 10, 0))
            Producto.objects.filter(pk=producto.pk).update(fecha_creacion=momento(INICIO, 9, 30))
            self.productos[clave] = producto

        # Apertura de 2 cajas de GD02: de ahí salen parte de las cartas sueltas
        desde = ultimo_movimiento()
        apertura = Apertura.objects.create(producto=self.productos["caja_gd02"], cantidad=2, usuario=self.admin)
        registrar_movimiento(apertura.producto, Tipo.APERTURA, 2, self.admin, f"Apertura {apertura.folio}", apertura.folio)
        fechar_movimientos(desde, momento(INICIO - 1, 11, 0))
        Apertura.objects.filter(pk=apertura.pk).update(fecha=momento(INICIO - 1, 11, 0))

        azar = random.Random(2026)  # el stock es siempre el mismo
        self.stocks = {}  # (código, estado) → StockCarta de la variante normal
        self.precios_hoy = {}
        for fila in leer_catalogo():
            codigo, variante, rareza = fila["codigo"], fila["variante"], fila["rareza"]
            precio = precio_en_pesos(fila["precio_usd"], rareza, variante)
            carta = Carta.objects.create(
                codigo=codigo, variante=variante, nombre=fila["nombre"], expansion=expansiones[fila["expansion"]],
                rareza=rareza, tipo=fila["tipo"], color=fila["color"],
            )
            Carta.objects.filter(pk=carta.pk).update(fecha_creacion=momento(INICIO - 1, 11, 30))
            carta.refresh_from_db()
            unidades = {"NM": stock_inicial(rareza, variante, azar), "LP": copias_lp(rareza, variante, azar)}
            if variante == NORMAL and codigo in PRECIOS_HISTORICOS:
                self.precios_hoy[codigo] = precio
                precio = PRECIOS_HISTORICOS[codigo][0][1]  # el gráfico parte del precio con que se cargó
                unidades = {"NM": azar.randint(2, 4), "LP": azar.randint(1, 2)}
            if variante == NORMAL and codigo in AGOTADAS:
                unidades = {"NM": 0, "LP": 0}
            for estado, cantidad in unidades.items():
                if estado == "LP" and not cantidad:
                    continue
                stock_carta = StockCarta.objects.create(
                    carta=carta, estado=estado, precio=precio if estado == "NM" else precio_lp(precio),
                )
                if cantidad:
                    referencia = apertura.folio if codigo.startswith("GD02") else ""
                    desde = ultimo_movimiento()
                    registrar_movimiento(stock_carta, Tipo.ENTRADA, cantidad, self.admin, "Stock inicial", referencia)
                    fechar_movimientos(desde, momento(INICIO - 1, 12, 0))
                if variante == NORMAL:
                    self.stocks[(codigo, estado)] = stock_carta

        for codigo, cantidad, porcentaje, dias in BUSCADAS:
            CartaBuscada.objects.create(
                carta=Carta.objects.get(codigo=codigo, variante=NORMAL), cantidad=cantidad, porcentaje=porcentaje,
                vigente_hasta=timezone.now() + timedelta(days=dias), destacada=True, creada_por=self.admin,
            )
        self.aplicados = set()

    def aplicar_precios(self, hasta_dias):
        """Aplica los cambios de precio de hace `hasta_dias` días o más que falten, con su fecha real."""
        for codigo, cambios in PRECIOS_HISTORICOS.items():
            for dias, precio_nm in cambios[1:]:
                if dias < hasta_dias or (codigo, dias) in self.aplicados:
                    continue
                precio_nm = precio_nm or self.precios_hoy[codigo]
                for estado, precio in (("NM", precio_nm), ("LP", precio_lp(precio_nm))):
                    if (codigo, estado) not in self.stocks:
                        continue
                    cambio = cambiar_precio(self.stocks[(codigo, estado)], precio, self.admin)
                    if cambio:
                        HistorialPrecio.objects.filter(pk=cambio.pk).update(fecha=momento(dias, 10, 15))
                self.aplicados.add((codigo, dias))

    # --- Compras a clientes (dan el costo de compra para el margen y el gráfico de costo) ---

    def comprar_a_cliente(self, cliente, codigo, cantidad, precio, dias):
        buscada = CartaBuscada.objects.get(carta__codigo=codigo, carta__variante=NORMAL)
        while (timezone.localdate() - timedelta(days=dias)).weekday() == 6:  # los domingos no hay visitas
            dias += 1
        fecha = momento(dias, 17, 0)
        cita = Cita.objects.create(cliente=cliente, fecha_hora=fecha)
        item = ItemCita.objects.create(cita=cita, carta_buscada=buscada, cantidad=cantidad)
        desde = ultimo_movimiento()
        compra = registrar_compra(cita, [(item, cantidad, "NM", precio, None)], Compra.MedioPago.TRANSFERENCIA, self.vendedor)
        cierre = fecha + timedelta(minutes=20)
        fechar_movimientos(desde, cierre)
        Compra.objects.filter(pk=compra.pk).update(fecha=cierre)
        Cita.objects.filter(pk=cita.pk).update(fecha_cierre=cierre)

    def crear_compras_a_clientes(self):
        self.comprar_a_cliente(self.clientes[3], "GD02-054", 2, 19000, 35)
        self.comprar_a_cliente(self.clientes[4], "GD02-054", 1, 19500, 31)

    def agendar_visita(self):
        """Una visita próxima (para probar «Atender» en la agenda): el próximo día hábil a las 17:30."""
        dia = timezone.localdate() + timedelta(days=1)
        while dia.weekday() == 6:
            dia += timedelta(days=1)
        cita = Cita.objects.create(cliente=self.clientes[1], comentario="Trae 2 Kshatriya en buen estado",
                                   fecha_hora=timezone.make_aware(datetime.combine(dia, time(17, 30))))
        buscada = CartaBuscada.objects.get(carta__codigo="GD01-044", carta__variante=NORMAL)
        ItemCita.objects.create(cita=cita, carta_buscada=buscada, cantidad=2)

    # --- Caja y ventas del último mes ---

    def abrir_caja_de_hoy(self):
        apertura = AperturaCaja.objects.create(
            fecha=timezone.localdate(), efectivo_inicial=FONDO_CAJA, usuario=self.vendedor, observacion="Fondo de siempre",
        )
        AperturaCaja.objects.filter(pk=apertura.pk).update(fecha_creacion=min(timezone.now(), momento(0, 10, 30)))

    def crear_ventas(self):
        # Cartas con stock (sin el arte dorado ++, que no se vende al paso) y sellado, con más sobres
        con_stock = list(StockCarta.objects.filter(stock__gt=0).exclude(carta__variante=Carta.Variante.PLUS_PLUS)
                         .select_related("carta__expansion").order_by("pk"))
        sellado = [self.productos[c] for c in ("sobre_gd01", "sobre_gd02", "sobre_gd02", "st01", "st03", "caja_gd02",
                                                "micas", "deckbox")]
        medios = [Venta.MedioPago.EFECTIVO, Venta.MedioPago.EFECTIVO, Venta.MedioPago.DEBITO,
                  Venta.MedioPago.CREDITO, Venta.MedioPago.TRANSFERENCIA]

        for dia in range(28, -1, -1):
            self.aplicar_precios(hasta_dias=dia)
            if dia == 15:
                self.recepcion_de_proveedor(dia)
            if dia == 8:
                self.comprar_a_cliente(self.clientes[2], "GD01-044", 1, 21000, dia)
            for _ in range(random.randint(1, 4) if dia else 2):
                lineas = []
                cartas = random.sample(con_stock, random.randint(1, 2))
                for item, cantidad in [(random.choice(sellado), random.randint(1, 3))] + [(c, 1) for c in cartas]:
                    item.refresh_from_db()  # el stock y el precio cambian con cada venta
                    if item.stock >= cantidad and getattr(getattr(item, "carta", None), "vendible", True):
                        lineas.append((item, cantidad))
                if not lineas:
                    continue
                desde = ultimo_movimiento()
                cliente = random.choice(self.clientes) if random.random() < 0.35 else None  # algunos se identifican
                venta = crear_venta(lineas, self.vendedor, canal=Venta.Canal.POS, medio_pago=random.choice(medios),
                                    cliente=cliente)
                if dia:  # las de hoy quedan con la hora actual
                    self.mover_fecha(venta, momento(dia), desde)

        # Ventas web: una entregada, una lista para retiro y una recién pagada
        for i, cliente in enumerate(self.clientes[:3]):
            item = self.stocks[("GD01-003", "NM")] if i == 0 else self.productos["sobre_gd02"]
            desde = ultimo_movimiento()
            venta = crear_venta_pendiente([(item, 1 + i)], cliente)
            confirmar_pago(venta)
            if i <= 1:
                marcar_lista_para_retiro(venta, self.vendedor)
            if i == 0:
                marcar_entregada(venta, self.vendedor)
            self.mover_fecha(venta, momento(3 - i), desde)

        # Una compra web anulada: queda en «Reembolsos» esperando que se le devuelva el dinero
        desde = ultimo_movimiento()
        venta = crear_venta_pendiente([(self.productos["sobre_gd01"], 3)], self.clientes[4])
        confirmar_pago(venta)
        self.mover_fecha(venta, momento(1, 12, 10), desde)
        anular_venta(venta, self.admin, "El cliente pidió anular: compró los sobres dos veces por error")

        # Una carta con la venta pausada (sigue en inventario y en «Se busca»)
        Carta.objects.get(codigo="GD01-044", variante=NORMAL).pausar_venta(self.admin, "Subió de precio tras el último torneo")

    def recepcion_de_proveedor(self, dia):
        proveedor = Proveedor.objects.create(
            nombre="Distribuidora TCG Mayorista", rut="76.086.428-5", contacto="Paula Herrera",
            telefono="+56223456789", email="ventas@distribuidora.example.com",
        )
        desde = ultimo_movimiento()
        recepcion = registrar_recepcion(
            proveedor, "F-10234", timezone.localdate() - timedelta(days=dia),
            [(self.productos["sobre_gd02"], 48, 2700), (self.productos["st01"], 6, 9900), (self.productos["micas"], 10, 8400)],
            self.admin, "Reposición GD02",
        )
        fechar_movimientos(desde, momento(dia, 11, 0))
        Recepcion.objects.filter(pk=recepcion.pk).update(fecha=momento(dia, 11, 0))

    @staticmethod
    def mover_fecha(venta, fecha, desde_movimiento):
        # fecha es automática: para repartir la demo en el mes se cambia después de crearla (con su kardex)
        Venta.objects.filter(pk=venta.pk).update(fecha=fecha)
        fechar_movimientos(desde_movimiento, fecha)

    # --- Torneos (publicados hace 12 días; 3 inscripciones del torneo semanal entran a la caja de hoy) ---

    def crear_torneos(self):
        ahora = timezone.localtime()
        for nombre, dias, cupos, precio, formato in [("Torneo semanal", 1, 16, 5000, "Estándar"),
                                                     ("Store Championship", 10, 32, 10000, "Estándar"),
                                                     ("Torneo sellado Dual Impact", 17, 24, 25000, "Sellado")]:
            fecha = (ahora + timedelta(days=dias)).replace(hour=18, minute=0, second=0, microsecond=0)
            desde = ultimo_movimiento()
            torneo = crear_torneo(
                {"nombre": nombre, "fecha_hora": fecha, "cupos": cupos, "formato": formato,
                 "premio_producto": self.productos["sobre_gd02"], "sobres_por_jugador": 2},
                precio=precio, usuario=self.admin,
            )
            guardar_reparto(torneo, [50, 30, 20])
            publicado = momento(12, 10, 0)  # se publicaron hace 12 días
            fechar_movimientos(desde, publicado)
            Torneo.objects.filter(pk=torneo.pk).update(fecha_creacion=publicado)
            Producto.objects.filter(pk=torneo.producto_inscripcion_id).update(fecha_creacion=publicado)
            for numero, cliente in enumerate(random.sample(self.clientes, random.randint(4, 9))):
                desde = ultimo_movimiento()
                inscripcion = inscribir_en_tienda(torneo, self.vendedor, Venta.MedioPago.EFECTIVO, jugador=cliente)
                if nombre == "Torneo semanal" and numero < 3:
                    continue  # estas se pagaron hoy: entran a la caja de hoy
                cuando = momento(random.randint(1, 11))
                self.mover_fecha(inscripcion.venta, cuando, desde)
                Inscripcion.objects.filter(pk=inscripcion.pk).update(fecha=cuando)

    # --- Caja: días anteriores cerrados (con retiros/depósitos) y movimientos de hoy ---

    def cerrar_cajas_anteriores(self):
        hoy = timezone.localdate()
        dias_con_ventas = sorted({
            (hoy - fecha).days for fecha in Venta.objects.filter(canal=Venta.Canal.POS)
            .exclude(estado=Venta.Estado.PENDIENTE).dates("fecha", "day") if fecha < hoy
        }, reverse=True)
        for dias in dias_con_ventas:
            fecha = hoy - timedelta(days=dias)
            apertura = AperturaCaja.objects.create(fecha=fecha, efectivo_inicial=FONDO_CAJA, usuario=self.vendedor)
            AperturaCaja.objects.filter(pk=apertura.pk).update(fecha_creacion=momento(dias, 10, 30))
            if dias == 9:
                self.movimiento_caja(fecha, MovimientoCaja.Tipo.INGRESO, MovimientoCaja.Motivo.SENCILLO, 10000,
                                     "Monedas de $100 y $500 del banco", momento(dias, 11, 0))
            sobrante = resumen_del_dia(fecha)["efectivo_esperado"] - FONDO_CAJA
            if sobrante >= 20000:  # al final del día se saca el efectivo y queda el fondo
                motivo = MovimientoCaja.Motivo.DEPOSITO if dias % 2 else MovimientoCaja.Motivo.RETIRO_DUENO
                detalle = "Depósito en BancoEstado" if dias % 2 else "Lo retira el dueño"
                self.movimiento_caja(fecha, MovimientoCaja.Tipo.RETIRO, motivo, sobrante // 10000 * 10000, detalle,
                                     momento(dias, 19, 45))
            esperado = resumen_del_dia(fecha)["efectivo_esperado"]
            if dias == 5:
                cierre = cerrar_caja(self.vendedor, esperado - 1000, "Faltaron $1.000: probable error en un vuelto",
                                     fecha=fecha)
            else:
                cierre = cerrar_caja(self.vendedor, esperado, fecha=fecha)
            CierreCaja.objects.filter(pk=cierre.pk).update(fecha_creacion=momento(dias, 20, 5))

    def movimiento_caja(self, fecha, tipo, motivo, monto, detalle, cuando):
        movimiento = MovimientoCaja.objects.create(
            fecha_caja=fecha, tipo=tipo, motivo=motivo, monto=monto, detalle=detalle, usuario=self.vendedor,
        )
        MovimientoCaja.objects.filter(pk=movimiento.pk).update(fecha=cuando)

    def movimientos_de_caja_de_hoy(self):
        registrar_movimiento_caja(self.vendedor, MovimientoCaja.Tipo.INGRESO, MovimientoCaja.Motivo.SENCILLO, 5000,
                                  "Monedas para vueltos")
        registrar_movimiento_caja(self.admin, MovimientoCaja.Tipo.RETIRO, MovimientoCaja.Motivo.GASTO, 3500,
                                  "Bolsas y cinta para pedidos web")

    def crear_deseos(self):
        for cliente in self.clientes[:3]:
            for codigo in sorted(AGOTADAS):
                agregar_deseo(cliente, Carta.objects.get(codigo=codigo, variante=NORMAL))
