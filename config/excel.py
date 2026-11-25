"""
Exportar a Excel (.xlsx) con openpyxl. Una sola función para todos los módulos:

    return respuesta_excel("ventas", [Hoja("Ventas", ["Folio", "Total"], filas, pesos=["Total"])])

- Encabezado en negrita con filtro y fila congelada; ancho de columnas automático.
- Columnas de pesos con formato $ y fechas como fecha de Excel (hora de Chile).
- Seguridad: un texto que empiece con = + - @ se guarda como texto, nunca como fórmula
  (si no, un nombre escrito por un cliente podría ejecutarse al abrir el archivo).
"""

from dataclasses import dataclass, field
from datetime import date, datetime
from io import BytesIO

from django.http import HttpResponse
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

FORMATO_PESOS = '"$"#,##0'
FORMATO_FECHA = "DD/MM/YYYY"
FORMATO_FECHA_HORA = "DD/MM/YYYY HH:MM"
TIPO_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@dataclass
class Hoja:
    titulo: str
    encabezados: list
    filas: list
    pesos: list = field(default_factory=list)  # nombres de columnas con montos


def _valor(valor):
    """Convierte lo que Excel no entiende (fechas con zona horaria, None)."""
    if isinstance(valor, datetime):
        return timezone.localtime(valor).replace(tzinfo=None) if timezone.is_aware(valor) else valor
    if valor is None:
        return ""
    return valor


def libro_excel(hojas):
    libro = Workbook()
    libro.remove(libro.active)
    for hoja in hojas:
        ws = libro.create_sheet(hoja.titulo[:31])  # Excel no acepta títulos de más de 31 letras
        ws.append(hoja.encabezados)
        for celda in ws[1]:
            celda.font = Font(bold=True, color="FFFFFF")
            celda.fill = PatternFill("solid", fgColor="6B21A8")
        columnas_pesos = {hoja.encabezados.index(nombre) for nombre in hoja.pesos}
        anchos = [len(str(e)) for e in hoja.encabezados]

        for fila in hoja.filas:
            ws.append([_valor(v) for v in fila])
            for i, celda in enumerate(ws[ws.max_row]):
                if isinstance(celda.value, str) and celda.value[:1] in ("=", "+", "-", "@"):
                    celda.data_type = "s"  # texto, no fórmula
                if i in columnas_pesos:
                    celda.number_format = FORMATO_PESOS
                elif isinstance(celda.value, datetime):
                    celda.number_format = FORMATO_FECHA_HORA
                elif isinstance(celda.value, date):
                    celda.number_format = FORMATO_FECHA
                largo = 16 if isinstance(celda.value, (date, datetime)) else len(str(celda.value))
                anchos[i] = max(anchos[i], largo)

        for i, ancho in enumerate(anchos, start=1):
            ws.column_dimensions[get_column_letter(i)].width = min(ancho + 2, 60)
        ws.freeze_panes = "A2"
        if hoja.filas:
            ws.auto_filter.ref = ws.dimensions
    return libro


def respuesta_excel(nombre, hojas):
    """Descarga `<nombre>_<fecha>.xlsx` con las hojas dadas."""
    archivo = BytesIO()
    libro_excel(hojas).save(archivo)
    respuesta = HttpResponse(archivo.getvalue(), content_type=TIPO_XLSX)
    respuesta["Content-Disposition"] = f'attachment; filename="{nombre}_{timezone.localdate():%Y-%m-%d}.xlsx"'
    return respuesta
