"""
Carga masiva de imágenes de cartas: un .zip o varias imágenes, cada una nombrada con el código de la carta.

    GD01-001.png                      → GD01-001 (normal)
    GD01-001+.png  o  GD01-001_p1.png → arte alternativo (+)
    GD01-001++.png o  GD01-001_p2.png → arte alternativo dorado (++)

Lo que va después del código no importa (GD01-001 Gundam.jpg también sirve), salvo las marcas de variante.
No hay vista previa: si una imagen quedó mal se sube otra y reemplaza a la anterior.
El .zip se lee en memoria con límites de cantidad y tamaño: nunca se descomprime en el disco.
"""

import re
import zipfile
import zlib
from pathlib import PurePosixPath

from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image, UnidentifiedImageError

from config.imagenes import reducir_imagen

from .models import Carta

FORMATOS = {".jpg", ".jpeg", ".png", ".webp"}
MAX_IMAGEN_BYTES = 5 * 1024 * 1024
MAX_ZIP_BYTES = 200 * 1024 * 1024
MAX_IMAGENES = 1000

CODIGO = re.compile(r"([A-Z]{1,4}[0-9]{0,3}-[0-9]{3})")
SUFIJO_ARCHIVO = {Carta.Variante.NORMAL: "", Carta.Variante.PLUS: "_p1", Carta.Variante.PLUS_PLUS: "_p2",
                  Carta.Variante.PROMO: "_promo"}


class ErrorImagenes(Exception):
    """El archivo completo no sirve (zip dañado, demasiadas imágenes...): no se carga nada."""


def leer_codigo(nombre):
    """("GD01-001", Variante) a partir del nombre del archivo, o (None, None) si no trae un código."""
    base = PurePosixPath(nombre).stem.upper()
    encontrado = CODIGO.search(base)
    if not encontrado:
        return None, None
    resto = base[encontrado.end():].lower()
    if "++" in resto or re.search(r"(?<![a-z0-9])p2(?![0-9])", resto):
        variante = Carta.Variante.PLUS_PLUS
    elif "+" in resto or re.search(r"(?<![a-z0-9])p1(?![0-9])", resto):
        variante = Carta.Variante.PLUS
    else:
        variante = Carta.Variante.NORMAL
    return encontrado.group(1), variante


def _es_imagen(nombre):
    return PurePosixPath(nombre).suffix.lower() in FORMATOS


def leer_archivos(archivos):
    """Lista de (nombre, contenido) de las imágenes subidas, abriendo los .zip. Cuenta lo que no es imagen."""
    imagenes, ignorados = [], 0
    for archivo in archivos:
        if archivo.name.lower().endswith(".zip"):
            try:
                with zipfile.ZipFile(archivo) as comprimido:
                    for info in comprimido.infolist():
                        nombre = PurePosixPath(info.filename.replace("\\", "/")).name
                        if info.is_dir() or info.filename.startswith("__MACOSX/") or nombre.startswith("."):
                            continue
                        if not _es_imagen(nombre):
                            ignorados += 1
                            continue
                        if info.file_size > MAX_IMAGEN_BYTES:
                            imagenes.append((nombre, None))  # se informa como error al asignar
                            continue
                        with comprimido.open(info) as entrada:
                            contenido = entrada.read(MAX_IMAGEN_BYTES + 1)  # por si el zip miente su tamaño
                        imagenes.append((nombre, contenido if len(contenido) <= MAX_IMAGEN_BYTES else None))
                        if len(imagenes) > MAX_IMAGENES:
                            raise ErrorImagenes(f"Son más de {MAX_IMAGENES} imágenes: súbelas en partes.")
            except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, NotImplementedError):
                raise ErrorImagenes(f"No se pudo abrir «{archivo.name}»: ¿está dañado o tiene contraseña?")
        elif _es_imagen(archivo.name):
            imagenes.append((archivo.name, archivo.read() if archivo.size <= MAX_IMAGEN_BYTES else None))
        else:
            ignorados += 1
    return imagenes, ignorados


def asignar_imagenes(archivos):
    """Asigna cada imagen a su carta (reemplaza la anterior). Devuelve un resumen para mostrar."""
    imagenes, ignorados = leer_archivos(archivos)
    resultado = {"asignadas": [], "reemplazadas": 0, "sin_carta": [], "errores": [], "ignorados": ignorados}
    usadas = set()
    for nombre, contenido in imagenes:
        codigo, variante = leer_codigo(nombre)
        if codigo is None:
            resultado["sin_carta"].append(f"{nombre} (el nombre no trae un código como GD01-001)")
            continue
        carta = Carta.objects.filter(codigo=codigo, variante=variante).first()
        if carta is None:
            resultado["sin_carta"].append(f"{nombre} (no hay una carta {codigo} {Carta.Variante(variante).label.lower()})")
            continue
        if carta.pk in usadas:
            resultado["errores"].append(f"{nombre}: venía otra imagen para {carta}; se dejó la primera.")
            continue
        if contenido is None:
            resultado["errores"].append(f"{nombre}: supera los 5 MB.")
            continue
        try:
            reemplazada = guardar_imagen(carta, nombre, contenido)
        except ImagenInvalida:
            resultado["errores"].append(f"{nombre}: no es una imagen JPG, PNG o WEBP válida.")
            continue
        resultado["reemplazadas"] += reemplazada
        usadas.add(carta.pk)
        resultado["asignadas"].append(carta)
    return resultado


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
