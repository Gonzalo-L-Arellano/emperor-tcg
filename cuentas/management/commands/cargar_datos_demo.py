"""
Carga datos de demostración en una base de datos VACÍA (para probar y para la presentación).

    python manage.py migrate
    python manage.py cargar_datos_demo

Crea usuarios (clave Demo12345), expansiones, productos, cartas con stock y precios, cartas buscadas,
torneos con inscritos, ventas del último mes (local y web), compras a clientes, aperturas y deseos.
No envía correos. Si la base ya tiene usuarios, no hace nada (para no mezclar con datos reales).
"""

import random
from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from compras.models import CartaBuscada, Cita, Compra, ItemCita
from compras.servicios import registrar_compra
from cuentas.models import Usuario
from inventario.models import Apertura, Carta, Categoria, Expansion, MovimientoStock, Producto, StockCarta
from inventario.stock import registrar_movimiento
from tienda.deseos import agregar_deseo
from torneos.servicios import crear_torneo, guardar_reparto, inscribir_en_tienda
from ventas.models import Venta
from ventas.servicios import confirmar_pago, crear_venta, crear_venta_pendiente, marcar_entregada, marcar_lista_para_retiro

CLAVE = "Demo12345"
Tipo = MovimientoStock.Tipo
C = Carta

# (código, nombre, rareza, tipo, color, precio NM)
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
                self.crear_torneos()
                self.crear_compras_a_clientes()
                self.crear_ventas()
                self.crear_deseos()
        finally:
            settings.EMAIL_BACKEND = backend_original
        self.stdout.write(self.style.SUCCESS(
            f"Datos de demostración cargados. Usuarios: admin, vendedor, cliente1 a cliente5 (clave {CLAVE})."
        ))

    # --- Usuarios ---

    def crear_usuarios(self):
        self.admin = Usuario.objects.create_superuser(
            "admin", "admin@example.com", CLAVE, first_name="Dueño", last_name="Tienda", apellido_materno="Emperor"
        )
        self.vendedor = Usuario.objects.create_user(
            "vendedor", "vendedor@example.com", CLAVE, rol=Usuario.Rol.VENDEDOR, first_name="Vale", last_name="Rojas",
            apellido_materno="Muñoz",
        )
        nombres = [
            ("Diego", "Muñoz", "Tapia"), ("Camila", "Soto", "Reyes"), ("Matías", "Pérez", "Castro"),
            ("Fernanda", "Díaz", "Rojas"), ("Tomás", "Vega", "Silva"),
        ]
        self.clientes = [
            Usuario.objects.create_user(
                f"cliente{i}", f"cliente{i}@example.com", CLAVE, first_name=n, last_name=p, apellido_materno=m,
                email_verificado=True,
            )
            for i, (n, p, m) in enumerate(nombres, start=1)
        ]

    # --- Inventario ---

    def crear_inventario(self):
        hoy = timezone.localdate()
        gd01 = Expansion.objects.create(codigo="GD01", nombre="Newtype Rising", fecha_lanzamiento=hoy - timedelta(days=120))
        gd02 = Expansion.objects.create(codigo="GD02", nombre="Dual Impact", fecha_lanzamiento=hoy - timedelta(days=30))
        sobres = Categoria.objects.create(nombre="Sobres")
        cajas = Categoria.objects.create(nombre="Cajas")
        inicio = Categoria.objects.create(nombre="Mazos de inicio")
        accesorios = Categoria.objects.create(nombre="Accesorios")

        self.productos = {}
        for clave, nombre, categoria, expansion, precio, stock in [
            ("sobre1", "Sobre GD01 Newtype Rising", sobres, gd01, 3990, 60),
            ("caja1", "Caja GD01 Newtype Rising (24 sobres)", cajas, gd01, 89990, 6),
            ("sobre2", "Sobre GD02 Dual Impact", sobres, gd02, 3990, 80),
            ("caja2", "Caja GD02 Dual Impact (24 sobres)", cajas, gd02, 89990, 3),
            ("st01", "Mazo de inicio ST01 Heroic Beginnings", inicio, gd01, 14990, 8),
            ("micas", "Micas Emperor TCG (60 unidades)", accesorios, None, 5990, 2),
        ]:
            producto = Producto.objects.create(nombre=nombre, categoria=categoria, expansion=expansion, precio=precio)
            # Costo aproximado del 65% del precio (como cargar_catalogo): da datos a la ganancia y a las recepciones
            registrar_movimiento(producto, Tipo.ENTRADA, stock, self.admin, "Stock inicial (demo)",
                                 costo_unitario=int(round(precio * 0.65, -1)))
            self.productos[clave] = producto

        # Apertura de 2 cajas de GD01: de ahí salen las cartas sueltas
        apertura = Apertura.objects.create(producto=self.productos["caja1"], cantidad=2, usuario=self.admin)
        registrar_movimiento(
            apertura.producto, Tipo.APERTURA, 2, self.admin, f"Apertura {apertura.folio}", apertura.folio
        )

        expansiones = {"GD01": gd01, "GD02": gd02}
        self.stocks = {}
        for codigo, nombre, rareza, tipo, color, precio in CARTAS:
            carta = Carta.objects.create(
                codigo=codigo, nombre=nombre, expansion=expansiones[codigo[:4]], rareza=rareza, tipo=tipo, color=color
            )
            for estado, factor, unidades in [("NM", 1, random.randint(2, 6)), ("LP", 0.8, random.randint(0, 3))]:
                stock_carta = StockCarta.objects.create(carta=carta, estado=estado, precio=round(precio * factor, -1))
                if codigo not in AGOTADAS and unidades:
                    referencia = apertura.folio if codigo.startswith("GD01") else ""
                    registrar_movimiento(stock_carta, Tipo.ENTRADA, unidades, self.admin, "Stock inicial (demo)", referencia)
                self.stocks[(codigo, estado)] = stock_carta

        for codigo, cantidad, porcentaje, dias in [("GD01-001", 4, 70, 10), ("GD02-001", 3, 75, 6), ("GD01-021", 2, 70, 3)]:
            CartaBuscada.objects.create(
                carta=Carta.objects.get(codigo=codigo), cantidad=cantidad, porcentaje=porcentaje,
                vigente_hasta=timezone.now() + timedelta(days=dias), destacada=True, creada_por=self.admin,
            )
        # Una carta con la venta pausada (sigue en inventario y en «Se busca»)
        Carta.objects.get(codigo="GD01-021").pausar_venta(self.admin, "Subió de precio tras el último torneo")

    # --- Torneos ---

    def crear_torneos(self):
        ahora = timezone.localtime()
        for nombre, dias, cupos, precio in [("Torneo semanal GD02", 1, 16, 5000), ("Store Championship", 10, 32, 10000)]:
            fecha = (ahora + timedelta(days=dias)).replace(hour=18, minute=0, second=0, microsecond=0)
            torneo = crear_torneo(
                {"nombre": nombre, "fecha_hora": fecha, "cupos": cupos, "formato": "Estándar",
                 "premio_producto": self.productos["sobre2"], "sobres_por_jugador": 2},
                precio=precio, usuario=self.admin,
            )
            guardar_reparto(torneo, [50, 30, 20])
            for cliente in self.clientes[: random.randint(3, 5)]:
                inscribir_en_tienda(torneo, self.vendedor, Venta.MedioPago.EFECTIVO, jugador=cliente)

    # --- Compras a clientes (dan el costo de compra para el reporte de ganancia) ---

    def crear_compras_a_clientes(self):
        buscada = CartaBuscada.objects.get(carta__codigo="GD01-001")
        for cliente, cantidad, precio in [(self.clientes[3], 2, 12000), (self.clientes[4], 1, 13000)]:
            cita = Cita.objects.create(cliente=cliente, fecha_hora=timezone.now() - timedelta(days=random.randint(3, 15)))
            item = ItemCita.objects.create(cita=cita, carta_buscada=buscada, cantidad=cantidad)
            registrar_compra(cita, [(item, cantidad, "NM", precio, None)], Compra.MedioPago.TRANSFERENCIA, self.vendedor)

    # --- Ventas del último mes ---

    def crear_ventas(self):
        ahora = timezone.now()
        con_stock = [s for s in self.stocks.values() if s.carta.codigo not in AGOTADAS]
        sellado = [self.productos[c] for c in ("sobre1", "sobre2", "st01", "caja2")]
        medios = [Venta.MedioPago.EFECTIVO, Venta.MedioPago.DEBITO, Venta.MedioPago.CREDITO, Venta.MedioPago.TRANSFERENCIA]

        for dia in range(28, 0, -1):
            for _ in range(random.randint(0, 3)):
                lineas = []
                for item, cantidad in [(random.choice(sellado), random.randint(1, 3)), (random.choice(con_stock), 1)]:
                    item.refresh_from_db()  # el stock cambia con cada venta
                    if item.stock >= cantidad:
                        lineas.append((item, cantidad))
                if not lineas:
                    continue
                venta = crear_venta(lineas, self.vendedor, canal=Venta.Canal.POS, medio_pago=random.choice(medios))
                self.mover_fecha(venta, ahora - timedelta(days=dia, hours=random.randint(0, 6)))

        # Ventas web: una entregada, una lista para retiro y una recién pagada
        for i, cliente in enumerate(self.clientes[:3]):
            item = self.stocks[("GD01-020", "NM")] if i == 0 else self.productos["sobre2"]
            venta = crear_venta_pendiente([(item, 1 + i)], cliente)
            confirmar_pago(venta)
            if i <= 1:
                marcar_lista_para_retiro(venta, self.vendedor)
            if i == 0:
                marcar_entregada(venta, self.vendedor)
            self.mover_fecha(venta, ahora - timedelta(days=3 - i))

    @staticmethod
    def mover_fecha(venta, fecha):
        # fecha es auto_now_add: para repartir la demo en el mes se cambia después de crearla
        Venta.objects.filter(pk=venta.pk).update(fecha=fecha)

    def crear_deseos(self):
        for cliente in self.clientes[:3]:
            for codigo in AGOTADAS:
                agregar_deseo(cliente, Carta.objects.get(codigo=codigo))
