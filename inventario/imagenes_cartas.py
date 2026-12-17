"""
Guardar imágenes de cartas y productos que vienen de afuera (lo usa `descargar_imagenes_cartas`).

Cada carta se guarda con el nombre que usa la lista oficial de cartas: GD01-001 (normal),
GD01-001_p1 (arte alternativo +), GD01-001_p2 (dorado ++). Una imagen puntual se cambia en
«Editar» de la carta o del producto.
"""

from pathlib import PurePosixPath

from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image, UnidentifiedImageError

from config.imagenes import reducir_imagen

from .models import Carta

MAX_IMAGEN_BYTES = 5 * 1024 * 1024
SUFIJO_ARCHIVO = {Carta.Variante.NORMAL: "", Carta.Variante.PLUS: "_p1", Carta.Variante.PLUS_PLUS: "_p2",
                  Carta.Variante.PROMO: "_promo"}


class ImagenInvalida(Exception):
    pass


def nombre_oficial(carta):
    """Nombre del archivo en la lista oficial de cartas: GD01-001, GD01-001_p1 (+) o GD01-001_p2 (++)."""
    return f"{carta.codigo}{SUFIJO_ARCHIVO[carta.variante]}"


def guardar_imagen(objeto, nombre, contenido, nombre_archivo=None):
    """Achica la imagen y se la deja a la carta o producto (borra la anterior). True si reemplazó otra.

    nombre_archivo: cómo se guarda (sin extensión); en una carta, por defecto su nombre oficial.
    """
    try:
        reducida = reducir_imagen(SimpleUploadedFile(nombre, contenido))
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError):
        raise ImagenInvalida(nombre) from None
    anterior = objeto.imagen.name
    extension = PurePosixPath(reducida.name).suffix
    objeto.imagen.save(f"{nombre_archivo or nombre_oficial(objeto)}{extension}", reducida, save=True)
    if anterior and anterior != objeto.imagen.name:
        objeto.imagen.storage.delete(anterior)
        return True
    return False
