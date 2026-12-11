"""Achica las imágenes que se suben para que el catálogo cargue rápido (sobre todo en el celular).

Una foto de 5 MB tomada con el teléfono pasa a pesar unos 50–150 KB: se gira según su orientación
(EXIF) y se reduce para que su lado mayor mida como máximo LADO_MAXIMO píxeles. Se guarda como JPG
(o PNG si tiene transparencia): son los formatos que WhatsApp e Instagram muestran al compartir un enlace.
"""

from io import BytesIO
from pathlib import Path

from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image, ImageOps

LADO_MAXIMO = 800
CALIDAD = 85


def reducir_imagen(imagen, lado_maximo=LADO_MAXIMO):
    imagen.seek(0)
    with Image.open(imagen) as original:
        foto = ImageOps.exif_transpose(original)
        transparente = foto.mode in ("RGBA", "LA") or "transparency" in foto.info
        foto = foto.convert("RGBA" if transparente else "RGB")
        foto.thumbnail((lado_maximo, lado_maximo))
        salida = BytesIO()
        if transparente:
            foto.save(salida, "PNG", optimize=True)
            extension, tipo = "png", "image/png"
        else:
            foto.save(salida, "JPEG", quality=CALIDAD, optimize=True, progressive=True)
            extension, tipo = "jpg", "image/jpeg"
    nombre = f"{Path(imagen.name).stem[:80]}.{extension}"
    return SimpleUploadedFile(nombre, salida.getvalue(), content_type=tipo)
