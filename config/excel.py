"""
Exportar a Excel (.xlsx) con openpyxl. Una sola función para todos los módulos:

    return respuesta_excel("ventas", [
        Hoja("Ventas", ["Folio", "Fecha", "Total"], filas, pesos=["Total"], totales=["Total"],
             titulo_largo="Ventas del local y la web", filtros=describir_filtros(request)),
    ])

Cada hoja queda lista para leer e imprimir:
- Arriba: «Emperor TCG · <título>», la fecha en que se generó y los filtros usados.
- Encabezado morado con filtro de Excel y la tabla congelada bajo el encabezado.
- Pesos con formato $ (punto de miles), porcentajes con %, fechas de Chile como fecha de Excel.
- Filas alternadas, bordes finos, anchos de columna automáticos y una fila de TOTAL si se pide.
- Impresión horizontal ajustada al ancho de la hoja.
- Seguridad: un texto que empiece con = + - @ se guarda como texto, nunca como fórmula
  (si no, un nombre escrito por un cliente podría ejecutarse al abrir el archivo).
"""

from datetime import date, datetime
from io import BytesIO

from django.http import HttpResponse
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

FORMATO_PESOS = '"$"#,##0;-"$"#,##0'
FORMATO_PORCENTAJE = "0%"
FORMATO_FECHA = "DD/MM/YYYY"
FORMATO_FECHA_HORA = "DD/MM/YYYY HH:MM"
TIPO_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

MORADO = "6B21A8"
LILA = "F5EEFC"
GRIS = "6B7280"
LINEA = Side(style="thin", color="D9D3E3")
BORDE = Border(left=LINEA, right=LINEA, top=LINEA, bottom=LINEA)
FILA_ENCABEZADO = 4  # filas 1-2: título y datos del archivo; fila 3 en blanco


class Hoja:
    """Una pestaña del Excel.

    - titulo: nombre de la pestaña (máximo 31 letras). titulo_largo: el título que se lee arriba (por defecto, el mismo).
    - pesos / porcentajes: nombres de columnas con montos en pesos o proporciones (0,25 = 25%).
    - totales: columnas que se suman en una fila TOTAL al final.
    - filtros: textos «Estado: Pagada» que explican qué se exportó (ver describir_filtros).
    """

    def __init__(self, titulo, encabezados, filas, pesos=None, porcentajes=None, totales=None, filtros=None,
                 titulo_largo=""):
        self.titulo = titulo
        self.encabezados = list(encabezados)
        self.filas = list(filas)
        self.pesos = list(pesos or [])
        self.porcentajes = list(porcentajes or [])
        self.totales = list(totales or [])
        self.filtros = list(filtros or [])
        self.titulo_largo = titulo_largo or titulo


# Nombres legibles de los filtros que llegan en la URL
NOMBRES_FILTROS = {
    "busqueda": "Búsqueda", "q": "Búsqueda", "desde": "Desde", "hasta": "Hasta", "estado": "Estado",
    "canal": "Canal", "medio_pago": "Medio de pago", "vendedor": "Vendedor", "usuario": "Usuario",
    "tipo": "Tipo", "causa": "Causa", "categoria": "Categoría", "expansion": "Expansión", "rareza": "Rareza",
    "color": "Color", "stock": "Stock", "venta": "Venta", "alerta": "Alerta de stock", "carta": "Carta",
    "direccion": "Cambio", "proveedor": "Proveedor", "retiro": "Retiro",
}
IGNORADOS = {"pagina", "por_pagina", "exportar", "csrfmiddlewaretoken"}


def _valor_filtro(clave, valor):
    """Muestra nombres en vez de números o códigos internos (expansion=3 → GD01)."""
    from cuentas.models import Usuario
    from inventario.models import Carta, Categoria, Expansion, Proveedor

    modelos = {"expansion": Expansion, "categoria": Categoria, "vendedor": Usuario, "usuario": Usuario,
               "carta": Carta, "proveedor": Proveedor}
    if clave in modelos and valor.isdigit():
        objeto = modelos[clave].objects.filter(pk=int(valor)).first()
        if objeto is not None:
            return getattr(objeto, "codigo", None) if clave == "expansion" else str(getattr(objeto, "username", objeto))
    if clave in ("desde", "hasta"):
        try:
            return date.fromisoformat(valor).strftime("%d/%m/%Y")
        except ValueError:
            return valor
    for opciones in _opciones_de(clave):
        if valor in opciones.values:
            return str(opciones(valor).label)  # DEBITO → Débito
    if valor.isupper():
        return valor.replace("_", " ").capitalize()
    return valor


def _opciones_de(clave):
    """Listas de opciones (TextChoices) que puede tener un filtro, para mostrar su nombre."""
    from inventario.models import Carta, MovimientoStock, StockCarta
    from torneos.models import Torneo
    from ventas.models import MovimientoCaja, Venta

    return {
        "estado": [Venta.Estado, StockCarta.Estado, Torneo.Estado], "canal": [Venta.Canal],
        "medio_pago": [Venta.MedioPago], "medio": [Venta.MedioReembolso], "tipo": [MovimientoStock.Tipo, MovimientoCaja.Tipo],
        "causa": [MovimientoStock.Causa], "rareza": [Carta.Rareza], "color": [Carta.Color],
    }.get(clave, [])


def describir_filtros(request):
    """['Estado: Pagada', 'Desde: 01/12/2026'] con los filtros usados en la página."""
    filtros = []
    for clave, valores in request.GET.lists():
        if clave in IGNORADOS:
            continue
        for valor in valores:
            valor = valor.strip()
            if valor:
                filtros.append(f"{NOMBRES_FILTROS.get(clave, clave.replace('_', ' ').capitalize())}: "
                               f"{_valor_filtro(clave, valor)}")
    return filtros


def _valor(valor):
    """Convierte lo que Excel no entiende (fechas con zona horaria, None)."""
    if isinstance(valor, datetime):
        return timezone.localtime(valor).replace(tzinfo=None) if timezone.is_aware(valor) else valor
    if valor is None:
        return ""
    return valor


def _escribir_hoja(ws, hoja):
    columnas = len(hoja.encabezados)
    ultima = get_column_letter(max(columnas, 1))

    # Título y datos del archivo
    ws["A1"] = f"Emperor TCG · {hoja.titulo_largo}"
    ws["A1"].font = Font(bold=True, size=14, color=MORADO)
    ahora = timezone.localtime()
    detalle = f"Generado el {ahora:%d/%m/%Y a las %H:%M} · {len(hoja.filas)} fila{'s' if len(hoja.filas) != 1 else ''}"
    if hoja.filtros:
        detalle += " · Filtros: " + "; ".join(hoja.filtros)
    ws["A2"] = detalle
    ws["A2"].font = Font(italic=True, size=9, color=GRIS)

    # Encabezado
    for indice, nombre in enumerate(hoja.encabezados, start=1):
        celda = ws.cell(row=FILA_ENCABEZADO, column=indice, value=nombre)
        celda.font = Font(bold=True, color="FFFFFF")
        celda.fill = PatternFill("solid", fgColor=MORADO)
        celda.alignment = Alignment(vertical="center", wrap_text=True)
        celda.border = BORDE
    ws.row_dimensions[FILA_ENCABEZADO].height = 30

    columnas_pesos = {hoja.encabezados.index(nombre) for nombre in hoja.pesos if nombre in hoja.encabezados}
    columnas_porcentaje = {hoja.encabezados.index(nombre) for nombre in hoja.porcentajes if nombre in hoja.encabezados}
    columnas_total = [hoja.encabezados.index(nombre) for nombre in hoja.totales if nombre in hoja.encabezados]
    anchos = [len(str(e)) for e in hoja.encabezados]
    sumas = {i: 0 for i in columnas_total}
    relleno_alterno = PatternFill("solid", fgColor=LILA)

    for numero, fila in enumerate(hoja.filas):
        fila_excel = FILA_ENCABEZADO + 1 + numero
        for i, valor in enumerate(fila):
            celda = ws.cell(row=fila_excel, column=i + 1, value=_valor(valor))
            celda.border = BORDE
            if numero % 2:
                celda.fill = relleno_alterno
            if isinstance(celda.value, str) and celda.value[:1] in ("=", "+", "-", "@"):
                celda.data_type = "s"  # texto, no fórmula
            if i in columnas_pesos:
                celda.number_format = FORMATO_PESOS
            elif i in columnas_porcentaje:
                celda.number_format = FORMATO_PORCENTAJE
            elif isinstance(celda.value, datetime):
                celda.number_format = FORMATO_FECHA_HORA
            elif isinstance(celda.value, date):
                celda.number_format = FORMATO_FECHA
            if i in sumas and isinstance(celda.value, (int, float)):
                sumas[i] += celda.value
            if isinstance(celda.value, (date, datetime)):
                largo = 16
            elif i in columnas_pesos and isinstance(celda.value, (int, float)):
                largo = len(f"{celda.value:,}") + 2
            else:
                largo = len(str(celda.value))
            if i < len(anchos):
                anchos[i] = max(anchos[i], largo)

    ultima_fila = FILA_ENCABEZADO + len(hoja.filas)
    if columnas_total and hoja.filas:
        fila_total = ultima_fila + 1
        ws.cell(row=fila_total, column=1, value="TOTAL").font = Font(bold=True)
        for i in range(columnas):
            celda = ws.cell(row=fila_total, column=i + 1)
            celda.border = Border(top=Side(style="medium", color=MORADO), bottom=LINEA)
            celda.font = Font(bold=True)
            if i in sumas:
                celda.value = sumas[i]
                celda.number_format = FORMATO_PESOS if i in columnas_pesos else "#,##0"

    for i, ancho in enumerate(anchos, start=1):
        ws.column_dimensions[get_column_letter(i)].width = min(max(ancho + 3, 10), 50)
    ws.freeze_panes = f"A{FILA_ENCABEZADO + 1}"
    if hoja.filas:
        ws.auto_filter.ref = f"A{FILA_ENCABEZADO}:{ultima}{ultima_fila}"
    else:
        ws.cell(row=FILA_ENCABEZADO + 1, column=1, value="Sin datos para los filtros elegidos.").font = Font(
            italic=True, color=GRIS
        )

    # Impresión: horizontal, al ancho de la hoja, repitiendo el encabezado en cada página
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_title_rows = f"{FILA_ENCABEZADO}:{FILA_ENCABEZADO}"
    ws.sheet_properties.tabColor = MORADO


def libro_excel(hojas):
    libro = Workbook()
    libro.remove(libro.active)
    for hoja in hojas:
        _escribir_hoja(libro.create_sheet(hoja.titulo[:31]), hoja)  # Excel no acepta títulos de más de 31 letras
    return libro


def respuesta_excel(nombre, hojas):
    """Descarga `<nombre>_<fecha>.xlsx` con las hojas dadas."""
    archivo = BytesIO()
    libro_excel(hojas).save(archivo)
    respuesta = HttpResponse(archivo.getvalue(), content_type=TIPO_XLSX)
    respuesta["Content-Disposition"] = f'attachment; filename="{nombre}_{timezone.localdate():%Y-%m-%d}.xlsx"'
    return respuesta
