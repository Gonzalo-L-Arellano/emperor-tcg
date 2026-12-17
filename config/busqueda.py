"""
Búsqueda de texto común: no distingue mayúsculas ni tildes y busca cada palabra por separado.

    ventas = buscar(ventas, "jose perez", "folio", "cliente__first_name", "cliente__last_name")

Encuentra «José Pérez» (aunque se escriba sin tildes o en minúsculas) y también «Pérez, José»:
cada palabra debe aparecer en alguno de los campos. Los campos se unen en un solo texto
normalizado (minúsculas y sin tildes) y se busca cada palabra dentro de él.

Por qué hace falta: en SQLite (desarrollo y presentación) `icontains` solo ignora mayúsculas en
letras sin tilde («Ñ» ≠ «ñ») y nunca ignora tildes («Jose» no encuentra «José»).
"""

import unicodedata

from django.db.models import CharField, Func, Value
from django.db.models.functions import Concat

# Letras con tilde y su versión sin tilde (para PostgreSQL, que tiene translate())
CON_TILDE = "áàäâãéèëêíìïîóòöôõúùüûñçÁÀÄÂÃÉÈËÊÍÌÏÎÓÒÖÔÕÚÙÜÛÑÇ"
SIN_TILDE = "aaaaaeeeeiiiiooooouuuuncaaaaaeeeeiiiiooooouuuunc"


def normalizar(texto):
    """'Pérez Ñuñoa' → 'perez nunoa' (minúsculas, sin tildes, espacios simples)."""
    sin_tildes = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode("ascii")
    return " ".join(sin_tildes.lower().split())


def _normalizar_sqlite(texto):
    return normalizar(texto) if texto is not None else None


class Normalizado(Func):
    """Texto de la base de datos en minúsculas y sin tildes, igual que normalizar() en Python."""

    output_field = CharField()

    def as_sqlite(self, compiler, connection, **extra):
        # SQLite no trae una función así: se registra la de Python en la conexión (es instantáneo)
        connection.ensure_connection()
        connection.connection.create_function("normalizar_texto", 1, _normalizar_sqlite, deterministic=True)
        return self.as_sql(compiler, connection, function="normalizar_texto", **extra)

    def as_postgresql(self, compiler, connection, **extra):
        return self.as_sql(
            compiler, connection, template=f"translate(lower(%(expressions)s), '{CON_TILDE}', '{SIN_TILDE}')", **extra
        )

    def as_sql(self, compiler, connection, function=None, template=None, **extra):
        # MySQL y otros: sus colaciones habituales ya ignoran tildes; basta con minúsculas
        if function is None and template is None:
            function = "LOWER"
        return super().as_sql(compiler, connection, function=function, template=template, **extra)


def buscar(queryset, texto, *campos):
    """Filtra `queryset` dejando lo que contiene TODAS las palabras de `texto` en alguno de los `campos`.

    `campos` pueden cruzar relaciones de uno a uno o de muchos a uno (cliente__first_name), no listas
    (detalles__descripcion), porque repetirían filas.
    """
    palabras = normalizar(texto).split()
    if not palabras or not campos:
        return queryset
    partes = []
    for campo in campos:
        partes += [campo, Value(" ")]
    unido = Concat(*partes, output_field=CharField()) if len(campos) > 1 else campos[0]
    queryset = queryset.annotate(_texto_busqueda=Normalizado(unido))
    for palabra in palabras:
        queryset = queryset.filter(_texto_busqueda__contains=palabra)
    return queryset
