"""
Carga datos de demostración en una base de datos VACÍA (para probar y para la presentación).

    python manage.py migrate
    python manage.py cargar_datos_demo

Crea usuarios (clave Demo12345), expansiones, productos, cartas con stock y precios, cartas buscadas,
torneos con inscritos, ventas del último mes (local y web), compras a clientes, una recepción de
proveedor, aperturas y deseos. Arma también una historia coherente para los gráficos y la caja:
- Cambios de precio repartidos en los últimos meses (gráfico de la ficha de la carta).
- Costos de compra en distintas fechas (costo promedio en el gráfico del dueño).
- Caja de cada día con ventas: apertura, retiros o depósitos y cierre (uno con diferencia).
  La caja de hoy queda ABIERTA para poder vender en el POS.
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
from inventario.models import (
    Apertura, Carta, Categoria, Expansion, HistorialPrecio, MovimientoStock, Producto, Proveedor, Recepcion, StockCarta,
)
from inventario.recepciones import registrar_recepcion
from inventario.stock import cambiar_precio, registrar_movimiento
from tienda.deseos import agregar_deseo
from torneos.servicios import crear_torneo, guardar_reparto, inscribir_en_tienda
from ventas.caja import cerrar_caja, registrar_movimiento_caja, resumen_del_dia
from ventas.models import AperturaCaja, CierreCaja, MovimientoCaja, Venta
from ventas.servicios import (
    anular_venta, confirmar_pago, crear_venta, crear_venta_pendiente, marcar_entregada, marcar_lista_para_retiro,
)

CLAVE = "Demo12345"
Tipo = MovimientoStock.Tipo
C = Carta
FONDO_CAJA = 30000
LANZAMIENTO_GD01 = 120  # hace cuántos días salió cada expansión
LANZAMIENTO_GD02 = 30

# (código, nombre, rareza, tipo, color, precio NM de hoy)
CARTAS = [
    ("GD01-001", "Gundam", C.Rareza.LEGEND_RARE, C.Tipo.UNIDAD, C.Color.AZUL, 18990),
    ("GD01-002", "Guncannon", C.Rareza.RARA, C.Tipo.UNIDAD, C.Color.AZUL, 3990),
    ("GD01-003", "Guntank", C.Rareza.INFRECUENTE, C.Tipo.UNIDAD, C.Color.AZUL, 1490),
    ("GD01-010", "Zaku II", C.Rareza.COMUN, C.Tipo.UNIDAD, C.Color.VERDE, 590),
    ("GD01-011", "Char's Zaku II", C.Rareza.RARA, C.Tipo.UNIDAD, C.Color.ROJO, 6990),
    ("GD01-012", "Gouf", C.Rareza.INFRECUENTE, C.Tipo.UNIDAD, C.Color.VERDE, 1290),
    ("GD01-020", "Amuro Ray", C.Rareza.RARA, C.Tipo.PILOTO, C.Color.AZUL, 7990),
    ("GD01-021", "Char Aznable", C.Rareza.LEGEND_RARE, C.Tipo.PILOTO, C.Color.ROJO, 14990),
    ("GD01-030", "White Base", C.Rareza.INFRECUENTE, C.Tipo.BASE, C.Color.BLANCO, 1990),
    ("GD01-040", "Beam Rifle", C.Rareza.COMUN, C.Tipo.COMANDO, C.Color.AZUL, 490),
    ("GD02-001", "Strike Freedom", C.Rareza.LEGEND_RARE, C.Tipo.UNIDAD, C.Color.BLANCO, 24990),
    ("GD02-002", "Justice", C.Rareza.RARA, C.Tipo.UNIDAD, C.Color.ROJO, 5990),
    ("GD02-010", "Kira Yamato", C.Rareza.RARA, C.Tipo.PILOTO, C.Color.BLANCO, 8990),
    ("GD02-011", "Athrun Zala", C.Rareza.INFRECUENTE, C.Tipo.PILOTO, C.Color.ROJO, 2490),
    ("GD02-020", "Archangel", C.Rareza.INFRECUENTE, C.Tipo.BASE, C.Color.BLANCO, 1790),
    ("GD02-030", "Barrier", C.Rareza.COMUN, C.Tipo.COMANDO, C.Color.MORADO, 390),
]
AGOTADAS = {"GD01-011", "GD02-002"}  # para probar la lista de deseos

# Precio NM a lo largo del tiempo, para el gráfico: [(hace cuántos días, precio)], del más antiguo al más nuevo.
# El primero es el precio con que se cargó la carta; el último debe ser el precio de hoy (CARTAS).
# LP sigue al NM (80%).
PRECIOS_HISTORICOS = {
    "GD01-001": [(LANZAMIENTO_GD01, 14990), (95, 16990), (60, 19990), (20, 18990)],
    "GD01-021": [(LANZAMIENTO_GD01, 9990), (100, 11990), (45, 13990), (10, 14990)],
    "GD01-020": [(LANZAMIENTO_GD01, 8990), (70, 7990)],
    "GD01-011": [(LANZAMIENTO_GD01, 5990), (50, 6990)],
    "GD01-010": [(LANZAMIENTO_GD01, 490), (40, 590)],
    "GD02-001": [(LANZAMIENTO_GD02, 29990), (21, 27990), (7, 24990)],
    "GD02-010": [(LANZAMIENTO_GD02, 6990), (14, 8990)],
}


def precio_lp(precio_nm):
    return round(precio_nm * 0.8, -1)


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
        for codigo, cambios in PRECIOS_HISTORICOS.items():
            assert cambios[-1][1] == next(c[5] for c in CARTAS if c[0] == codigo), codigo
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
            f"Datos de demostración cargados. Usuarios: admin, vendedor, cliente1 a cliente5 (clave {CLAVE}). "
            "La caja de hoy quedó abierta."
        ))

    # --- Usuarios ---

    def crear_usuarios(self):
        self.admin = Usuario.objects.create_superuser(
            "admin", "admin@example.com", CLAVE, first_name="Dueño", last_name="Tienda", apellido_materno="Emperor"
        )
        self.vendedor = Usuario.objects.create_user(
            "vendedor", "vendedor@example.com", CLAVE, rol=Usuario.Rol.VENDEDOR, first_name="Vale", last_name="Rojas",
            apellido_materno="Muñoz", telefono="+56987654321",
        )
        nombres = [
            ("Diego", "Muñoz", "Tapia"), ("Camila", "Soto", "Reyes"), ("Matías", "Pérez", "Castro"),
            ("Fernanda", "Díaz", "Rojas"), ("Tomás", "Vega", "Silva"),
        ]
        self.clientes = [
            Usuario.objects.create_user(
                f"cliente{i}", f"cliente{i}@example.com", CLAVE, first_name=n, last_name=p, apellido_materno=m,
                email_verificado=True, telefono=f"+5691234567{i}",
            )
            for i, (n, p, m) in enumerate(nombres, start=1)
        ]
        Usuario.objects.filter(pk__in=[c.pk for c in self.clientes]).update(date_joined=momento(LANZAMIENTO_GD01, 12, 0))

    # --- Inventario ---

    def crear_inventario(self):
        hoy = timezone.localdate()
        gd01 = Expansion.objects.create(codigo="GD01", nombre="Newtype Rising",
                                        fecha_lanzamiento=hoy - timedelta(days=LANZAMIENTO_GD01))
        gd02 = Expansion.objects.create(codigo="GD02", nombre="Dual Impact",
                                        fecha_lanzamiento=hoy - timedelta(days=LANZAMIENTO_GD02))
        sobres = Categoria.objects.create(nombre="Sobres")
        cajas = Categoria.objects.create(nombre="Cajas")
        inicio = Categoria.objects.create(nombre="Mazos de inicio")
        accesorios = Categoria.objects.create(nombre="Accesorios")

        self.productos = {}
        for clave, nombre, categoria, expansion, precio, stock in [
            ("sobre1", "Sobre GD01 Newtype Rising", sobres, gd01, 3990, 60),
            ("caja1", "Caja GD01 Newtype Rising (24 sobres)", cajas, gd01, 89990, 6),
            ("sobre2", "Sobre GD02 Dual Impact", sobres, gd02, 3990, 60),
            ("caja2", "Caja GD02 Dual Impact (24 sobres)", cajas, gd02, 89990, 3),
            ("st01", "Mazo de inicio ST01 Heroic Beginnings", inicio, gd01, 14990, 8),
            ("micas", "Micas Emperor TCG (60 unidades)", accesorios, None, 5990, 2),
        ]:
            dias = LANZAMIENTO_GD02 if expansion == gd02 else LANZAMIENTO_GD01
            desde = ultimo_movimiento()
            producto = Producto.objects.create(nombre=nombre, categoria=categoria, expansion=expansion, precio=precio)
            # Costo aproximado del 65% del precio (como cargar_catalogo): da datos al margen y a las recepciones
            registrar_movimiento(producto, Tipo.ENTRADA, stock, self.admin, "Stock inicial (demo)",
                                 costo_unitario=int(round(precio * 0.65, -1)))
            fechar_movimientos(desde, momento(dias, 10, 0))
            Producto.objects.filter(pk=producto.pk).update(fecha_creacion=momento(dias, 9, 30))
            self.productos[clave] = producto

        # Apertura de 2 cajas de GD01: de ahí salen las cartas sueltas de GD01
        desde = ultimo_movimiento()
        apertura = Apertura.objects.create(producto=self.productos["caja1"], cantidad=2, usuario=self.admin)
        registrar_movimiento(apertura.producto, Tipo.APERTURA, 2, self.admin, f"Apertura {apertura.folio}", apertura.folio)
        fechar_movimientos(desde, momento(LANZAMIENTO_GD01 - 1, 11, 0))
        Apertura.objects.filter(pk=apertura.pk).update(fecha=momento(LANZAMIENTO_GD01 - 1, 11, 0))

        expansiones = {"GD01": gd01, "GD02": gd02}
        self.stocks = {}
        for codigo, nombre, rareza, tipo, color, precio in CARTAS:
            dias = LANZAMIENTO_GD01 - 1 if codigo.startswith("GD01") else LANZAMIENTO_GD02
            precio_inicial = PRECIOS_HISTORICOS[codigo][0][1] if codigo in PRECIOS_HISTORICOS else precio
            carta = Carta.objects.create(
                codigo=codigo, nombre=nombre, expansion=expansiones[codigo[:4]], rareza=rareza, tipo=tipo, color=color
            )
            Carta.objects.filter(pk=carta.pk).update(fecha_creacion=momento(dias, 11, 30))
            carta.refresh_from_db()
            for estado, unidades in [("NM", random.randint(2, 6)), ("LP", random.randint(0, 3))]:
                inicial = precio_inicial if estado == "NM" else precio_lp(precio_inicial)
                stock_carta = StockCarta.objects.create(carta=carta, estado=estado, precio=inicial)
                if codigo not in AGOTADAS and unidades:
                    referencia = apertura.folio if codigo.startswith("GD01") else ""
                    desde = ultimo_movimiento()
                    registrar_movimiento(stock_carta, Tipo.ENTRADA, unidades, self.admin, "Stock inicial (demo)", referencia)
                    fechar_movimientos(desde, momento(dias, 12, 0))
                self.stocks[(codigo, estado)] = stock_carta

        for codigo, cantidad, porcentaje, dias in [("GD01-001", 4, 70, 10), ("GD02-001", 3, 75, 6), ("GD01-021", 2, 70, 3)]:
            CartaBuscada.objects.create(
                carta=Carta.objects.get(codigo=codigo), cantidad=cantidad, porcentaje=porcentaje,
                vigente_hasta=timezone.now() + timedelta(days=dias), destacada=True, creada_por=self.admin,
            )
        self.aplicados = set()

    def aplicar_precios(self, hasta_dias):
        """Aplica los cambios de precio de hace `hasta_dias` días o más que falten, con su fecha real."""
        for codigo, cambios in PRECIOS_HISTORICOS.items():
            for dias, precio_nm in cambios[1:]:
                if dias < hasta_dias or (codigo, dias) in self.aplicados:
                    continue
                for estado, precio in (("NM", precio_nm), ("LP", precio_lp(precio_nm))):
                    cambio = cambiar_precio(self.stocks[(codigo, estado)], precio, self.admin)
                    if cambio:
                        HistorialPrecio.objects.filter(pk=cambio.pk).update(fecha=momento(dias, 10, 15))
                self.aplicados.add((codigo, dias))

    # --- Compras a clientes (dan el costo de compra para el margen y el gráfico de costo) ---

    def comprar_a_cliente(self, cliente, codigo, cantidad, precio, dias):
        buscada = CartaBuscada.objects.get(carta__codigo=codigo)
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
        self.comprar_a_cliente(self.clientes[3], "GD01-001", 2, 12000, 35)
        self.comprar_a_cliente(self.clientes[4], "GD01-001", 1, 13000, 31)

    def agendar_visita(self):
        """Una visita próxima (para probar «Atender» en la agenda): el próximo día hábil a las 17:30."""
        dia = timezone.localdate() + timedelta(days=1)
        while dia.weekday() == 6:
            dia += timedelta(days=1)
        cita = Cita.objects.create(cliente=self.clientes[1], comentario="Trae 2 Strike Freedom en buen estado",
                                   fecha_hora=timezone.make_aware(datetime.combine(dia, time(17, 30))))
        ItemCita.objects.create(cita=cita, carta_buscada=CartaBuscada.objects.get(carta__codigo="GD02-001"), cantidad=2)

    # --- Caja y ventas del último mes ---

    def abrir_caja_de_hoy(self):
        apertura = AperturaCaja.objects.create(
            fecha=timezone.localdate(), efectivo_inicial=FONDO_CAJA, usuario=self.vendedor, observacion="Fondo de siempre",
        )
        AperturaCaja.objects.filter(pk=apertura.pk).update(fecha_creacion=min(timezone.now(), momento(0, 10, 30)))

    def crear_ventas(self):
        con_stock = [s for s in self.stocks.values() if s.carta.codigo not in AGOTADAS]
        sellado = [self.productos[c] for c in ("sobre1", "sobre2", "st01", "caja2")]
        medios = [Venta.MedioPago.EFECTIVO, Venta.MedioPago.EFECTIVO, Venta.MedioPago.DEBITO,
                  Venta.MedioPago.CREDITO, Venta.MedioPago.TRANSFERENCIA]

        for dia in range(28, -1, -1):
            self.aplicar_precios(hasta_dias=dia)
            if dia == 15:
                self.recepcion_de_proveedor(dia)
            if dia == 8:
                self.comprar_a_cliente(self.clientes[2], "GD02-001", 1, 17000, dia)
            for _ in range(random.randint(1, 3) if dia else 2):
                lineas = []
                for item, cantidad in [(random.choice(sellado), random.randint(1, 3)), (random.choice(con_stock), 1)]:
                    item.refresh_from_db()  # el stock y el precio cambian con cada venta
                    if item.stock >= cantidad and getattr(getattr(item, "carta", None), "vendible", True):
                        lineas.append((item, cantidad))
                if not lineas:
                    continue
                desde = ultimo_movimiento()
                venta = crear_venta(lineas, self.vendedor, canal=Venta.Canal.POS, medio_pago=random.choice(medios))
                if dia:  # las de hoy quedan con la hora actual
                    self.mover_fecha(venta, momento(dia), desde)

        # Ventas web: una entregada, una lista para retiro y una recién pagada
        for i, cliente in enumerate(self.clientes[:3]):
            item = self.stocks[("GD01-020", "NM")] if i == 0 else self.productos["sobre2"]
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
        venta = crear_venta_pendiente([(self.productos["sobre1"], 3)], self.clientes[4])
        confirmar_pago(venta)
        self.mover_fecha(venta, momento(1, 12, 10), desde)
        anular_venta(venta, self.admin, "El cliente pidió anular: compró los sobres dos veces por error")

        # Una carta con la venta pausada (sigue en inventario y en «Se busca»)
        Carta.objects.get(codigo="GD01-021").pausar_venta(self.admin, "Subió de precio tras el último torneo")

    def recepcion_de_proveedor(self, dia):
        proveedor = Proveedor.objects.create(
            nombre="Distribuidora Bandai Chile", rut="76.086.428-5", contacto="Paula Herrera",
            telefono="+56223456789", email="ventas@distribuidora.example.com",
        )
        desde = ultimo_movimiento()
        recepcion = registrar_recepcion(
            proveedor, "F-10234", timezone.localdate() - timedelta(days=dia),
            [(self.productos["sobre2"], 48, 2700), (self.productos["st01"], 6, 9900), (self.productos["micas"], 10, 3500)],
            self.admin, "Reposición GD02",
        )
        fechar_movimientos(desde, momento(dia, 11, 0))
        Recepcion.objects.filter(pk=recepcion.pk).update(fecha=momento(dia, 11, 0))

    @staticmethod
    def mover_fecha(venta, fecha, desde_movimiento):
        # fecha es automática: para repartir la demo en el mes se cambia después de crearla (con su kardex)
        Venta.objects.filter(pk=venta.pk).update(fecha=fecha)
        fechar_movimientos(desde_movimiento, fecha)

    # --- Torneos (las inscripciones de hoy entran en efectivo a la caja de hoy) ---

    def crear_torneos(self):
        ahora = timezone.localtime()
        for nombre, dias, cupos, precio, formato in [("Torneo semanal GD02", 1, 16, 5000, "Estándar"),
                                                     ("Store Championship", 10, 32, 10000, "Estándar"),
                                                     ("Sellado de lanzamiento GD02", 17, 24, 25000, "Sellado")]:
            fecha = (ahora + timedelta(days=dias)).replace(hour=18, minute=0, second=0, microsecond=0)
            torneo = crear_torneo(
                {"nombre": nombre, "fecha_hora": fecha, "cupos": cupos, "formato": formato,
                 "premio_producto": self.productos["sobre2"], "sobres_por_jugador": 2},
                precio=precio, usuario=self.admin,
            )
            guardar_reparto(torneo, [50, 30, 20])
            for cliente in self.clientes[: random.randint(2, 5)]:
                inscribir_en_tienda(torneo, self.vendedor, Venta.MedioPago.EFECTIVO, jugador=cliente)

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
            for codigo in AGOTADAS:
                agregar_deseo(cliente, Carta.objects.get(codigo=codigo))
