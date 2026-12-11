"""
Carga el catálogo real de Gundam Card Game (GD01 Newtype Rising y GD02 Dual Impact),
producto sellado y una cuenta de cada rol.

    python manage.py cargar_catalogo

- Cartas: inventario/datos/catalogo_gundam.csv (código, nombre, variante, rareza, tipo, color y
  precio de mercado en USD). Los precios en pesos se calculan desde ese valor con un mínimo por
  rareza: son una referencia para probar, el dueño los ajusta (o los reemplaza con la importación Excel).
- Stock inicial aleatorio pero siempre el mismo (semilla fija): más copias de comunes, pocas LR y
  arte alternativo casi siempre agotado.
- El producto sellado entra con una recepción de un proveedor de ejemplo (factura «CATALOGO-1»),
  a un costo cercano al 65% del precio de venta: así los reportes de ganancia y valorización
  tienen datos. Las cartas sueltas quedan sin costo registrado (como las que salen de sobres).
- Se puede correr sobre una base con datos: no duplica cartas, productos ni usuarios que ya existan.
"""

import csv
import math
import random
from datetime import date
from pathlib import Path

from django.core.management.base import BaseCommand
from django.db import transaction

from cuentas.models import Usuario
from inventario.models import Carta, Categoria, Expansion, MovimientoStock, Producto, Proveedor, StockCarta
from inventario.recepciones import registrar_recepcion
from inventario.stock import registrar_movimiento

ARCHIVO = Path(__file__).resolve().parents[2] / "datos" / "catalogo_gundam.csv"
DOLAR = 1100  # pesos por dólar de mercado (incluye margen de la tienda)
PRECIO_MINIMO = {"C": 300, "U": 500, "R": 990, "LR": 2990}
MINIMO_VARIANTE = {"PLUS": 5990, "PLUS_PLUS": 49990}

CUENTAS = [
    # usuario, clave, rol, nombre, apellido paterno, apellido materno, correo
    ("admin", "Emperor-Admin-2026", Usuario.Rol.ADMINISTRADOR, "Dueño", "Tienda", "Emperor", "emperortcgcontacto@gmail.com"),
    ("vendedor", "Emperor-Venta-2026", Usuario.Rol.VENDEDOR, "Valentina", "Rojas", "Muñoz", "vendedor@emperortcg.cl"),
    ("cliente", "Emperor-Cliente-2026", Usuario.Rol.CLIENTE, "Gonzalo", "Leyton", "Arellano", "gonzaloleytonhd@gmail.com"),
]

PROVEEDOR = {"nombre": "Distribuidora de ejemplo", "rut": "76.086.428-5", "contacto": "Ventas mayoristas"}
PORCENTAJE_COSTO = 0.65  # costo aproximado del sellado respecto del precio de venta

EXPANSIONES = [("GD01", "Newtype Rising", date(2025, 7, 25)), ("GD02", "Dual Impact", date(2025, 10, 25))]

# nombre, categoría, expansión, precio, stock
SELLADO = [
    ("Sobre Newtype Rising [GD01]", "Sobres", "GD01", 3990, 48),
    ("Caja Newtype Rising [GD01] (24 sobres)", "Cajas", "GD01", 84990, 4),
    ("Sobre Dual Impact [GD02]", "Sobres", "GD02", 3990, 72),
    ("Caja Dual Impact [GD02] (24 sobres)", "Cajas", "GD02", 84990, 6),
    ("Starter Deck Heroic Beginnings [ST01]", "Mazos de inicio", None, 14990, 3),
    ("Starter Deck Wings of Advance [ST02]", "Mazos de inicio", None, 14990, 2),
    ("Starter Deck Zeon's Rush [ST03]", "Mazos de inicio", None, 14990, 4),
    ("Starter Deck SEED Strike [ST04]", "Mazos de inicio", None, 14990, 3),
    ("Starter Deck Iron Bloom [ST05]", "Mazos de inicio", None, 14990, 5),
    ("Starter Deck Clan Unity [ST06]", "Mazos de inicio", None, 14990, 5),
]


def precio_en_pesos(usd, rareza, variante):
    minimo = MINIMO_VARIANTE.get(variante, PRECIO_MINIMO[rareza])
    valor = max(float(usd) * DOLAR, minimo)
    return math.ceil(valor / 100) * 100 - 10  # 1.990, 2.990...


def stock_inicial(rareza, variante, azar):
    if variante == "PLUS_PLUS":
        return 0
    if variante == "PLUS":
        return azar.choice([0, 0, 1])
    return {"C": azar.randint(4, 12), "U": azar.randint(2, 8), "R": azar.randint(1, 4), "LR": azar.randint(0, 2)}[rareza]


class Command(BaseCommand):
    help = "Carga el catálogo real de cartas (GD01 y GD02), producto sellado y una cuenta de cada rol."

    def handle(self, *args, **options):
        azar = random.Random(2026)
        with transaction.atomic():
            admin = self.crear_cuentas()
            expansiones = {
                codigo: Expansion.objects.get_or_create(codigo=codigo, defaults={"nombre": nombre, "fecha_lanzamiento": fecha})[0]
                for codigo, nombre, fecha in EXPANSIONES
            }
            productos = self.crear_sellado(expansiones, admin)
            cartas, unidades = self.crear_cartas(expansiones, admin, azar)
        self.stdout.write(self.style.SUCCESS(
            f"Catálogo cargado: {cartas} cartas nuevas ({unidades} unidades en stock) y {productos} productos sellados nuevos."
        ))

    def crear_cuentas(self):
        for usuario, clave, rol, nombre, paterno, materno, correo in CUENTAS:
            if Usuario.objects.filter(username=usuario).exists():
                self.stdout.write(self.style.WARNING(f"La cuenta «{usuario}» ya existía: no se cambió su clave."))
                continue
            datos = {"rol": rol, "first_name": nombre, "last_name": paterno, "apellido_materno": materno}
            if rol == Usuario.Rol.ADMINISTRADOR:
                Usuario.objects.create_superuser(usuario, correo, clave, **datos)
            else:
                Usuario.objects.create_user(usuario, correo, clave, email_verificado=True, **datos)
            self.stdout.write(f"Cuenta creada: {usuario} / {clave} ({rol.label})")
        return Usuario.objects.filter(rol=Usuario.Rol.ADMINISTRADOR).order_by("pk").first()

    def crear_sellado(self, expansiones, admin):
        lineas = []
        for nombre, categoria, expansion, precio, stock in SELLADO:
            if Producto.objects.filter(nombre=nombre).exists():
                continue
            producto = Producto.objects.create(
                nombre=nombre, categoria=Categoria.objects.get_or_create(nombre=categoria)[0],
                expansion=expansiones.get(expansion), precio=precio,
            )
            lineas.append((producto, stock, round(precio * PORCENTAJE_COSTO, -1)))
        if lineas:
            proveedor = Proveedor.objects.get_or_create(rut=PROVEEDOR["rut"], defaults=PROVEEDOR)[0]
            documento = f"CATALOGO-{proveedor.recepciones.count() + 1}"
            registrar_recepcion(proveedor, documento, date.today(), lineas, admin, "Stock inicial (catálogo)")
        return len(lineas)

    def crear_cartas(self, expansiones, admin, azar):
        nuevas = unidades = 0
        with open(ARCHIVO, encoding="utf-8") as archivo:
            for fila in csv.DictReader(archivo):
                carta, creada = Carta.objects.get_or_create(
                    codigo=fila["codigo"], variante=fila["variante"],
                    defaults={"nombre": fila["nombre"], "expansion": expansiones[fila["expansion"]],
                              "rareza": fila["rareza"], "tipo": fila["tipo"], "color": fila["color"]},
                )
                if not creada:
                    continue
                nuevas += 1
                precio = precio_en_pesos(fila["precio_usd"], fila["rareza"], fila["variante"])
                nm = StockCarta.objects.create(carta=carta, estado="NM", precio=precio)
                cantidad = stock_inicial(fila["rareza"], fila["variante"], azar)
                # Comunes e infrecuentes: a veces también hay copias jugadas (LP) a menor precio
                lp = azar.randint(1, 3) if fila["rareza"] in ("C", "U") and fila["variante"] == "NORMAL" and azar.random() < 0.4 else 0
                for stock_carta, unidades_estado in [(nm, cantidad), (None, lp)]:
                    if not unidades_estado:
                        continue
                    if stock_carta is None:
                        stock_carta = StockCarta.objects.create(carta=carta, estado="LP", precio=max(round(precio * 0.8, -1), 200))
                    registrar_movimiento(stock_carta, MovimientoStock.Tipo.ENTRADA, unidades_estado, admin, "Stock inicial (catálogo)")
                    unidades += unidades_estado
        return nuevas, unidades
