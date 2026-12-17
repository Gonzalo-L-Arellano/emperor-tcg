"""
Catálogo real de Gundam Card Game que usan cargar_catalogo y cargar_datos_demo.

- Cartas: inventario/datos/catalogo_gundam.csv (GD01 Newtype Rising y GD02 Dual Impact: código,
  variante, nombre, rareza, tipo, color y precio de mercado en dólares).
- Precio en pesos: el de mercado convertido, con un mínimo por rareza. Es una referencia: el dueño
  lo ajusta en la ficha o lo reemplaza con la importación Excel.
- Producto sellado y accesorios con sus nombres reales.
"""

import csv
import math
from datetime import date
from pathlib import Path

ARCHIVO = Path(__file__).resolve().parent / "datos" / "catalogo_gundam.csv"
DOLAR = 1100  # pesos por dólar de mercado (incluye margen de la tienda)
PRECIO_MINIMO = {"C": 300, "U": 500, "R": 990, "LR": 2990}
MINIMO_VARIANTE = {"PLUS": 5990, "PLUS_PLUS": 49990}
PORCENTAJE_LP = 0.8  # una carta LP vale el 80% de la NM

EXPANSIONES = [("GD01", "Newtype Rising", date(2025, 7, 25)), ("GD02", "Dual Impact", date(2025, 10, 25))]

# clave, nombre, categoría, expansión, precio, stock
SELLADO = [
    ("sobre_gd01", "Sobre Newtype Rising [GD01]", "Sobres", "GD01", 3990, 48),
    ("caja_gd01", "Caja Newtype Rising [GD01] (24 sobres)", "Cajas", "GD01", 84990, 4),
    ("sobre_gd02", "Sobre Dual Impact [GD02]", "Sobres", "GD02", 3990, 72),
    ("caja_gd02", "Caja Dual Impact [GD02] (24 sobres)", "Cajas", "GD02", 84990, 8),
    ("st01", "Starter Deck Heroic Beginnings [ST01]", "Mazos de inicio", None, 14990, 3),
    ("st02", "Starter Deck Wings of Advance [ST02]", "Mazos de inicio", None, 14990, 2),
    ("st03", "Starter Deck Zeon's Rush [ST03]", "Mazos de inicio", None, 14990, 6),
    ("st04", "Starter Deck SEED Strike [ST04]", "Mazos de inicio", None, 14990, 3),
    ("st05", "Starter Deck Iron Bloom [ST05]", "Mazos de inicio", None, 14990, 5),
    ("st06", "Starter Deck Clan Unity [ST06]", "Mazos de inicio", None, 14990, 5),
    ("micas", "Micas Dragon Shield Matte negras (100 unidades)", "Accesorios", None, 12990, 12),
    ("deckbox", "Deck box Ultimate Guard Boulder 100+", "Accesorios", None, 9990, 10),
]

# Imagen oficial de cada producto de Bandai (páginas de productos de gundam-gcg.com, revisadas el 17-12-2026).
# La caja de GD02 y los accesorios no tienen: se suben a mano en Producto sellado → Editar.
_IMAGENES = "https://www.gundam-gcg.com/gcg/bccard/en/news/2025"
IMAGENES_SELLADO = {
    "sobre_gd01": f"{_IMAGENES}/05/02/jqgSEjsgfRDGj0ZE/thumbnail_en.webp",
    "caja_gd01": f"{_IMAGENES}/05/02/HyMGmyfemdNM8Zm1/thumbnail_box_en.webp",
    "sobre_gd02": f"{_IMAGENES}/08/01/dIACPCZRPSpmQEaI/GD02_thumbnail_en.webp",
    "st01": f"{_IMAGENES}/05/02/2AHDwiYnPGavjwkL/thumbnail_en.webp",
    "st02": f"{_IMAGENES}/05/02/ZkHT5OQB50KW4NBT/thumbnail_en.webp",
    "st03": f"{_IMAGENES}/05/02/tRAT1GqS69u0sfeC/thumbnail_en.webp",
    "st04": f"{_IMAGENES}/05/02/vPN9lPZMbYQIIabb/thumbnail_en.webp",
    "st05": f"{_IMAGENES}/08/01/IfqISkNibd2hZBgQ/ST05_thumbnail_en.webp",
    "st06": f"{_IMAGENES}/08/01/u8QYORbaolTG4XTI/ST06_thumbnail_en.webp",
}


def leer_catalogo():
    """Filas del CSV como diccionarios (una por carta y variante)."""
    with open(ARCHIVO, encoding="utf-8") as archivo:
        return list(csv.DictReader(archivo))


def redondear_precio(valor):
    """Precio "de tienda": 590, 2.990, 30.990 (sube al siguiente 100, o 1.000 sobre $10.000, y resta 10)."""
    paso = 1000 if valor >= 10000 else 100
    return math.ceil(valor / paso) * paso - 10


def precio_en_pesos(usd, rareza, variante):
    minimo = MINIMO_VARIANTE.get(variante, PRECIO_MINIMO[rareza])
    return redondear_precio(max(float(usd) * DOLAR, minimo))


def precio_lp(precio_nm):
    return max(redondear_precio(precio_nm * PORCENTAJE_LP), 200)


def stock_inicial(rareza, variante, azar):
    """Más copias de comunes, pocas LR y el arte alternativo casi siempre agotado."""
    if variante == "PLUS_PLUS":
        return 0
    if variante == "PLUS":
        return azar.choice([0, 0, 1])
    return {"C": azar.randint(4, 12), "U": azar.randint(2, 8), "R": azar.randint(1, 4), "LR": azar.randint(0, 2)}[rareza]


def copias_lp(rareza, variante, azar):
    """Comunes e infrecuentes: a veces también hay copias jugadas (LP) a menor precio."""
    if rareza in ("C", "U") and variante == "NORMAL" and azar.random() < 0.4:
        return azar.randint(1, 3)
    return 0
