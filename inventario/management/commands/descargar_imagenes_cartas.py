"""
Descarga las imágenes oficiales de las cartas (lista de cartas de Bandai) y se las asigna a cada carta.

    python manage.py descargar_imagenes_cartas              # solo las cartas que no tienen imagen
    python manage.py descargar_imagenes_cartas --todas      # vuelve a bajarlas todas (reemplaza)
    python manage.py descargar_imagenes_cartas --expansion GD01

La imagen de cada carta está en URL_IMAGEN con el mismo nombre que usa la carga por lote:
GD01-001 (normal), GD01-001_p1 (arte alternativo +) y GD01-001_p2 (dorado ++).
Baja una imagen a la vez con una pausa corta para no cargar el sitio (unos 3 minutos para 294 cartas).
Necesita internet. Las imágenes quedan en la carpeta media/ de este computador.
"""

import ssl
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from django.core.management.base import BaseCommand, CommandError

from inventario.imagenes_cartas import MAX_IMAGEN_BYTES, ImagenInvalida, guardar_imagen, nombre_oficial
from inventario.models import Carta

URL_IMAGEN = "https://www.gundam-gcg.com/en/images/cards/card/{nombre}.webp"
PAUSA = 0.4  # segundos entre una descarga y otra
MAX_FALLAS_SEGUIDAS = 5  # sin internet o el sitio no responde: se detiene


def contexto_ssl():
    """Valida el certificado del sitio con los del sistema operativo, como el navegador.

    En Windows, Python a veces no encuentra la autoridad que firmó el certificado y falla con
    CERTIFICATE_VERIFY_FAILED aunque el navegador abra la página. truststore usa la validación
    de Windows (que baja lo que falte); sin truststore se usa la de Python.
    """
    try:
        import truststore
    except ImportError:
        return ssl.create_default_context()
    return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)


def descargar(url, contexto=None):
    pedido = Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; EmperorTCG/1.0)"})
    with urlopen(pedido, timeout=20, context=contexto) as respuesta:
        contenido = respuesta.read(MAX_IMAGEN_BYTES + 1)
    if len(contenido) > MAX_IMAGEN_BYTES:
        raise ImagenInvalida(url)
    return contenido


class Command(BaseCommand):
    help = "Descarga las imágenes oficiales de las cartas y se las asigna (por defecto, solo a las que no tienen)."

    def add_arguments(self, parser):
        parser.add_argument("--todas", action="store_true", help="Vuelve a bajar también las que ya tienen imagen.")
        parser.add_argument("--expansion", help="Solo las cartas de una expansión (ej: GD01).")

    def handle(self, *args, **opciones):
        cartas = Carta.objects.filter(activo=True).exclude(variante=Carta.Variante.PROMO).order_by("codigo", "variante")
        if not opciones["todas"]:
            cartas = cartas.filter(imagen="")
        if opciones["expansion"]:
            cartas = cartas.filter(expansion__codigo__iexact=opciones["expansion"])
        total = cartas.count()
        if not total:
            self.stdout.write(self.style.SUCCESS("Todas las cartas ya tienen imagen. Usa --todas para bajarlas de nuevo."))
            return

        self.stdout.write(f"Descargando {total} imágenes desde la lista oficial de cartas...")
        contexto = contexto_ssl()
        cargadas, no_estan, con_error, fallas_seguidas = 0, [], [], 0
        for numero, carta in enumerate(cartas, start=1):
            nombre = nombre_oficial(carta)
            try:
                contenido = descargar(URL_IMAGEN.format(nombre=nombre), contexto)
                guardar_imagen(carta, f"{nombre}.webp", contenido)
            except HTTPError as error:
                (no_estan if error.code == 404 else con_error).append(f"{nombre} (HTTP {error.code})")
                fallas_seguidas = 0 if error.code == 404 else fallas_seguidas + 1
            except (URLError, TimeoutError, OSError) as error:
                con_error.append(f"{nombre} ({getattr(error, 'reason', error)})")
                fallas_seguidas += 1
            except ImagenInvalida:
                con_error.append(f"{nombre} (no llegó una imagen válida)")
                fallas_seguidas += 1
            else:
                cargadas += 1
                fallas_seguidas = 0
            if fallas_seguidas >= MAX_FALLAS_SEGUIDAS:
                raise CommandError(
                    f"Fallaron {MAX_FALLAS_SEGUIDAS} descargas seguidas (la última: {con_error[-1]}). "
                    "Revisa la conexión a internet y vuelve a correr el comando: sigue con las que faltan."
                )
            if numero % 25 == 0 or numero == total:
                self.stdout.write(f"  {numero} de {total}...")
            time.sleep(PAUSA)

        self.stdout.write(self.style.SUCCESS(f"Listo: {cargadas} imágenes cargadas."))
        if no_estan:
            self.stdout.write(self.style.WARNING(
                f"{len(no_estan)} no están en la lista oficial (súbelas a mano en Cartas sueltas → Imágenes): "
                + ", ".join(no_estan)
            ))
        if con_error:
            self.stdout.write(self.style.WARNING(
                f"{len(con_error)} con error (vuelve a correr el comando para reintentar): " + ", ".join(con_error)
            ))
