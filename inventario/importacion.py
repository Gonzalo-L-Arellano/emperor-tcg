"""
Importación de productos y cartas desde Excel (.xlsx) y plantillas descargables.

Funciona "todo o nada" y en dos pasos (con vista previa):
1. leer_*: lee las filas del Excel (valores simples, se pueden guardar en la sesión).
2. revisar_*: revisa TODAS las filas sin guardar nada; si alguna tiene un error lanza
   ErrorImportacion con la lista. Si están bien, devuelve el plan (qué se va a hacer).
   vista_previa_* lo muestra para que la persona confirme.
3. aplicar_*: al confirmar, guarda el plan en una sola transacción, usando las
   funciones de stock.py (así quedan los movimientos y el historial de precios).
La vista vuelve a revisar las filas al confirmar (algo pudo cambiar entre medio).
importar_productos/importar_cartas hacen todo de una vez (los usan las pruebas).
"""

from zipfile import BadZipFile

from django.db import transaction
from openpyxl import Workbook, load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from openpyxl.styles import Font, PatternFill

from config.validadores import CANTIDAD_MAXIMA, CODIGO_CARTA, PRECIO_MAXIMO, TIENE_LETRA_O_NUMERO

from .models import Carta, Categoria, Expansion, MovimientoStock, Producto, StockCarta
from .stock import cambiar_precio, registrar_movimiento

MAX_FILAS = 5000
MOTIVO = "Importación desde Excel"

COLUMNAS_PRODUCTOS = [
    "sku", "nombre", "categoria", "expansion", "precio", "stock", "stock_minimo", "stock_critico", "descripcion",
]
COLUMNAS_CARTAS = [
    "codigo", "variante", "nombre", "expansion", "rareza", "tipo", "color", "estado", "precio", "stock",
]

# Escrituras alternativas aceptadas en el Excel → valor interno
ALIAS_VARIANTE = {"": "NORMAL", "+": "PLUS", "++": "PLUS_PLUS"}


class ErrorImportacion(Exception):
    def __init__(self, errores):
        super().__init__(f"{len(errores)} errores en el archivo")
        self.errores = errores


# --- Lectura y conversión de valores ---


def _texto(valor):
    if valor is None:
        return ""
    if isinstance(valor, float) and valor.is_integer():
        valor = int(valor)
    return str(valor).strip()


def _entero(valor, nombre, errores, fila, obligatorio=False, por_defecto=None, minimo=0):
    """Convierte a entero aceptando 15990, 15990.0, "15.990" o "$15.990"."""
    texto = _texto(valor).replace("$", "").replace(".", "").replace(" ", "")
    if texto == "":
        if obligatorio:
            errores.append(f"Fila {fila}: falta {nombre}.")
        return por_defecto
    if not texto.lstrip("-").isdigit():
        errores.append(f"Fila {fila}: {nombre} debe ser un número entero ('{valor}').")
        return None
    numero = int(texto)
    if numero < minimo:
        errores.append(f"Fila {fila}: {nombre} debe ser mayor o igual a {minimo}.")
        return None
    maximo = PRECIO_MAXIMO if nombre == "precio" else CANTIDAD_MAXIMA
    if numero > maximo:
        errores.append(f"Fila {fila}: {nombre} no puede superar {maximo:,}.".replace(",", "."))
        return None
    return numero


def _opcion(valor, choices, nombre, errores, fila, obligatorio=True, alias=None):
    """Acepta el valor interno o el nombre visible, sin importar mayúsculas. Ej: 'UNIDAD' o 'Unidad'."""
    texto = _texto(valor)
    if alias and texto.lower() in alias:
        return alias[texto.lower()]
    if texto == "":
        if obligatorio:
            errores.append(f"Fila {fila}: falta {nombre}.")
        return ""
    for interno, visible in choices:
        if texto.upper() == interno or texto.lower() == visible.lower():
            return interno
    permitidos = ", ".join(interno for interno, _ in choices)
    errores.append(f"Fila {fila}: {nombre} '{texto}' no es válido. Use: {permitidos}.")
    return None


def _simple(valor):
    """Texto, número o vacío: así las filas se pueden guardar en la sesión mientras se confirma."""
    if valor is None or isinstance(valor, (str, int, float)):
        return valor
    return str(valor)  # fechas u otros valores raros: como texto


def leer_filas(archivo, columnas, obligatorias):
    """Devuelve una lista de (número de fila, diccionario columna → valor)."""
    try:
        libro = load_workbook(archivo, read_only=True, data_only=True)
    except (InvalidFileException, BadZipFile, KeyError, ValueError, OSError):
        raise ErrorImportacion(["No se pudo leer el archivo. Verifique que sea un Excel .xlsx válido."])

    hoja = libro.worksheets[0]
    filas = hoja.iter_rows(values_only=True)
    encabezado = [_texto(celda).lower() for celda in next(filas, [])]
    faltantes = [columna for columna in obligatorias if columna not in encabezado]
    if faltantes:
        libro.close()
        raise ErrorImportacion([f"Faltan columnas en la primera fila: {', '.join(faltantes)}."])

    resultado = []
    for numero, valores in enumerate(filas, start=2):
        if all(_texto(valor) == "" for valor in valores):
            continue  # fila vacía
        fila = {
            columna: _simple(valores[i]) for i, columna in enumerate(encabezado) if columna in columnas and i < len(valores)
        }
        resultado.append((numero, fila))
        if len(resultado) > MAX_FILAS:
            libro.close()
            raise ErrorImportacion([f"El archivo supera el máximo de {MAX_FILAS} filas."])
    libro.close()

    if not resultado:
        raise ErrorImportacion(["El archivo no tiene filas con datos."])
    return resultado


# --- Productos ---


def leer_productos(archivo):
    return leer_filas(archivo, COLUMNAS_PRODUCTOS, ["nombre", "categoria", "precio"])


def revisar_productos(filas):
    """Revisa las filas sin guardar nada. Devuelve el plan: una acción por fila.

    {"tipo": "crear", "fila", "datos", "stock"} o {"tipo": "sumar", "fila", "producto", "stock"}.
    Lanza ErrorImportacion.
    """
    errores = []
    acciones = []
    nombres_vistos = set()

    for fila, datos in filas:
        sku = _texto(datos.get("sku")).upper()
        stock = _entero(datos.get("stock"), "stock", errores, fila, por_defecto=0)

        if sku:
            producto = Producto.objects.select_related("categoria", "expansion").filter(sku=sku).first()
            if producto is None:
                errores.append(f"Fila {fila}: no existe un producto con SKU {sku}.")
            elif stock:
                acciones.append({"tipo": "sumar", "fila": fila, "producto": producto, "stock": stock})
            continue

        nombre = _texto(datos.get("nombre"))
        if not nombre or not TIENE_LETRA_O_NUMERO.search(nombre):
            errores.append(f"Fila {fila}: falta nombre.")
            continue
        if nombre.lower() in nombres_vistos:
            errores.append(f"Fila {fila}: el producto '{nombre}' está repetido en el archivo.")
            continue
        nombres_vistos.add(nombre.lower())
        if Producto.objects.filter(nombre__iexact=nombre, activo=True).exists():
            errores.append(f"Fila {fila}: ya existe '{nombre}'. Para sumar stock, indique su SKU.")
            continue

        categoria = Categoria.objects.filter(nombre__iexact=_texto(datos.get("categoria")), activo=True).first()
        if categoria is None:
            errores.append(f"Fila {fila}: la categoría '{_texto(datos.get('categoria'))}' no existe (créela en el panel: Inventario → Categorías).")

        expansion = None
        codigo_expansion = _texto(datos.get("expansion")).upper()
        if codigo_expansion:
            expansion = Expansion.objects.filter(codigo=codigo_expansion).first()
            if expansion is None:
                errores.append(f"Fila {fila}: la expansión '{codigo_expansion}' no existe (créela en el panel: Inventario → Expansiones).")
            elif not expansion.activa:
                errores.append(f"Fila {fila}: la expansión '{codigo_expansion}' está desactivada.")

        precio = _entero(datos.get("precio"), "precio", errores, fila, obligatorio=True, minimo=1)
        minimo = _entero(datos.get("stock_minimo"), "stock_minimo", errores, fila, por_defecto=5)
        critico = _entero(datos.get("stock_critico"), "stock_critico", errores, fila, por_defecto=2)
        if minimo is not None and critico is not None and critico > minimo:
            errores.append(f"Fila {fila}: stock_critico no puede ser mayor que stock_minimo.")

        acciones.append({"tipo": "crear", "fila": fila, "stock": stock, "datos": dict(
            nombre=nombre, categoria=categoria, expansion=expansion, precio=precio,
            stock_minimo=minimo, stock_critico=critico, descripcion=_texto(datos.get("descripcion")),
        )})

    if errores:
        raise ErrorImportacion(errores)
    return acciones


def vista_previa_productos(acciones):
    """Lo que se va a cargar, fila por fila, para que la persona lo confirme."""
    filas = []
    for accion in acciones:
        if accion["tipo"] == "crear":
            datos = accion["datos"]
            filas.append({
                "fila": accion["fila"], "accion": "Nuevo", "sku": "", "nombre": datos["nombre"],
                "categoria": datos["categoria"], "expansion": datos["expansion"], "precio": datos["precio"],
                "stock_actual": None, "stock_queda": accion["stock"],
                "minimo": datos["stock_minimo"], "critico": datos["stock_critico"],
            })
        else:
            producto = accion["producto"]
            filas.append({
                "fila": accion["fila"], "accion": "Suma stock", "sku": producto.sku, "nombre": producto.nombre,
                "categoria": producto.categoria, "expansion": producto.expansion, "precio": producto.precio,
                "stock_actual": producto.stock, "stock_queda": producto.stock + accion["stock"],
                "minimo": producto.stock_minimo, "critico": producto.stock_critico,
            })
    resumen = [
        ("Productos nuevos", sum(1 for accion in acciones if accion["tipo"] == "crear")),
        ("Productos que suman stock", sum(1 for accion in acciones if accion["tipo"] == "sumar")),
        ("Unidades que entran", sum(accion["stock"] for accion in acciones)),
    ]
    return {"filas": filas, "resumen": resumen}


def aplicar_productos(acciones, usuario):
    """Guarda el plan de revisar_productos. Devuelve un diccionario con los contadores."""
    resumen = {"creados": 0, "con_stock": 0}
    with transaction.atomic():
        for accion in acciones:
            if accion["tipo"] == "crear":
                producto = Producto.objects.create(**accion["datos"])
                resumen["creados"] += 1
            else:
                producto = accion["producto"]
            if accion["stock"]:
                registrar_movimiento(producto, MovimientoStock.Tipo.ENTRADA, accion["stock"], usuario, MOTIVO)
                resumen["con_stock"] += 1
    return resumen


def importar_productos(archivo, usuario):
    """Crea productos nuevos o suma stock a los existentes (si la fila trae SKU), sin vista previa."""
    return aplicar_productos(revisar_productos(leer_productos(archivo)), usuario)


# --- Cartas ---


def leer_cartas(archivo):
    return leer_filas(archivo, COLUMNAS_CARTAS, ["codigo", "nombre", "expansion", "rareza", "tipo", "estado", "precio"])


def revisar_cartas(filas):
    """Cada fila es una carta en un estado. Revisa sin guardar nada y devuelve el plan:

    {"cartas_nuevas": {(codigo, variante): datos}, "filas": [una por carta+estado]}. Lanza ErrorImportacion.
    """
    errores = []
    filas_validas = []
    cartas_nuevas = {}  # (codigo, variante) → datos de la carta, para crearla una sola vez
    estados_vistos = set()

    for fila, datos in filas:
        codigo = _texto(datos.get("codigo")).upper()
        if not codigo:
            errores.append(f"Fila {fila}: falta codigo.")
            continue
        if not CODIGO_CARTA.match(codigo):
            errores.append(f"Fila {fila}: el código '{codigo}' no tiene el formato de la carta (ej: GD01-001).")
            continue
        variante = _opcion(datos.get("variante"), Carta.Variante.choices, "variante", errores, fila, alias=ALIAS_VARIANTE)
        estado = _opcion(datos.get("estado"), StockCarta.Estado.choices, "estado", errores, fila)
        precio = _entero(datos.get("precio"), "precio", errores, fila, minimo=1)
        stock = _entero(datos.get("stock"), "stock", errores, fila, por_defecto=0)
        if None in (variante, estado):
            continue

        clave_estado = (codigo, variante, estado)
        if clave_estado in estados_vistos:
            errores.append(f"Fila {fila}: {codigo} {estado} está repetido en el archivo.")
            continue
        estados_vistos.add(clave_estado)

        nombre = _texto(datos.get("nombre"))
        carta = Carta.objects.filter(codigo=codigo, variante=variante).first()
        if carta is not None:
            if nombre and nombre.lower() != carta.nombre.lower():
                errores.append(f"Fila {fila}: {codigo} ya existe con el nombre '{carta.nombre}', no '{nombre}'.")
                continue
        elif (codigo, variante) in cartas_nuevas:
            if nombre and nombre.lower() != cartas_nuevas[(codigo, variante)]["nombre"].lower():
                errores.append(f"Fila {fila}: {codigo} aparece con dos nombres distintos en el archivo.")
                continue
        else:
            datos_carta = _validar_carta_nueva(datos, codigo, variante, nombre, errores, fila)
            if datos_carta is None:
                continue
            cartas_nuevas[(codigo, variante)] = datos_carta

        stock_carta = None
        if carta is not None:
            stock_carta = StockCarta.objects.filter(carta=carta, estado=estado).first()
        if stock_carta is None and precio is None:
            errores.append(f"Fila {fila}: {codigo} {estado} es nuevo, indique su precio.")
            continue

        filas_validas.append(dict(
            fila=fila, clave_carta=(codigo, variante), carta=carta, stock_carta=stock_carta,
            estado=estado, precio=precio, stock=stock,
        ))

    if errores:
        raise ErrorImportacion(errores)
    return {"cartas_nuevas": cartas_nuevas, "filas": filas_validas}


def vista_previa_cartas(plan):
    """Lo que se va a cargar, fila por fila, para que la persona lo confirme."""
    filas = []
    for fila in plan["filas"]:
        codigo, variante = fila["clave_carta"]
        stock_carta = fila["stock_carta"]
        nueva = fila["carta"] is None
        if nueva:
            accion = "Carta nueva"
        elif stock_carta is None:
            accion = "Estado nuevo"
        else:
            cambios = []
            if fila["precio"] and fila["precio"] != stock_carta.precio:
                cambios.append("cambia precio")
            if fila["stock"]:
                cambios.append("suma stock")
            accion = " y ".join(cambios).capitalize() or "Sin cambios"
        filas.append({
            "fila": fila["fila"], "accion": accion, "codigo": codigo,
            "variante": "" if variante == Carta.Variante.NORMAL else Carta.Variante(variante).label,
            "nombre": plan["cartas_nuevas"][fila["clave_carta"]]["nombre"] if nueva else fila["carta"].nombre,
            "estado": StockCarta.Estado(fila["estado"]).label,
            "precio_actual": stock_carta.precio if stock_carta else None,
            "precio_nuevo": fila["precio"] or (stock_carta.precio if stock_carta else None),
            "stock_actual": stock_carta.stock if stock_carta else None,
            "stock_queda": (stock_carta.stock if stock_carta else 0) + (fila["stock"] or 0),
        })
    resumen = [
        ("Cartas nuevas", len(plan["cartas_nuevas"])),
        ("Estados nuevos", sum(1 for fila in plan["filas"] if fila["stock_carta"] is None)),
        ("Precios que cambian", sum(
            1 for fila in filas if fila["precio_actual"] is not None and fila["precio_nuevo"] != fila["precio_actual"]
        )),
        ("Unidades que entran", sum(fila["stock"] or 0 for fila in plan["filas"])),
    ]
    return {"filas": filas, "resumen": resumen}


def aplicar_cartas(plan, usuario):
    """Guarda el plan de revisar_cartas. Devuelve un diccionario con los contadores."""
    cartas_nuevas, filas_validas = plan["cartas_nuevas"], plan["filas"]
    resumen = {"cartas_creadas": 0, "estados_creados": 0, "precios_cambiados": 0, "con_stock": 0}
    with transaction.atomic():
        creadas = {}
        for clave, datos_carta in cartas_nuevas.items():
            creadas[clave] = Carta.objects.create(**datos_carta)
            resumen["cartas_creadas"] += 1

        for fila in filas_validas:
            stock_carta = fila["stock_carta"]
            if stock_carta is None:
                carta = creadas.get(fila["clave_carta"]) or Carta.objects.get(
                    codigo=fila["clave_carta"][0], variante=fila["clave_carta"][1]
                )
                stock_carta = StockCarta.objects.create(
                    carta=carta, estado=fila["estado"], precio=fila["precio"]
                )
                resumen["estados_creados"] += 1
            elif fila["precio"] and cambiar_precio(stock_carta, fila["precio"], usuario):
                resumen["precios_cambiados"] += 1

            if fila["stock"]:
                registrar_movimiento(stock_carta, MovimientoStock.Tipo.ENTRADA, fila["stock"], usuario, MOTIVO)
                resumen["con_stock"] += 1
    return resumen


def importar_cartas(archivo, usuario):
    """Crea lo que falte, suma stock y actualiza precios, sin vista previa."""
    return aplicar_cartas(revisar_cartas(leer_cartas(archivo)), usuario)


def _validar_carta_nueva(datos, codigo, variante, nombre, errores, fila):
    cantidad_errores = len(errores)
    if not nombre:
        errores.append(f"Fila {fila}: {codigo} es nueva, falta nombre.")
    codigo_expansion = _texto(datos.get("expansion")).upper()
    expansion = Expansion.objects.filter(codigo=codigo_expansion).first()
    if expansion is None:
        errores.append(f"Fila {fila}: la expansión '{codigo_expansion}' no existe (créela en el panel: Inventario → Expansiones).")
    elif not expansion.activa:
        errores.append(f"Fila {fila}: la expansión '{codigo_expansion}' está desactivada.")
    rareza = _opcion(datos.get("rareza"), Carta.Rareza.choices, "rareza", errores, fila)
    tipo = _opcion(datos.get("tipo"), Carta.Tipo.choices, "tipo", errores, fila)
    color = _opcion(datos.get("color"), Carta.Color.choices, "color", errores, fila, obligatorio=False)

    if len(errores) > cantidad_errores:
        return None
    return dict(
        codigo=codigo, variante=variante, nombre=nombre, expansion=expansion,
        rareza=rareza, tipo=tipo, color=color,
    )


# --- Plantillas ---


def _plantilla(columnas, ejemplos, valores_permitidos):
    libro = Workbook()
    hoja = libro.active
    hoja.title = "Datos"
    hoja.append(columnas)
    for celda in hoja[1]:
        celda.font = Font(bold=True, color="FFFFFF")
        celda.fill = PatternFill(start_color="1F1F1F", end_color="1F1F1F", fill_type="solid")
    for ejemplo in ejemplos:
        hoja.append(ejemplo)
    for i, columna in enumerate(columnas):
        hoja.column_dimensions[hoja.cell(row=1, column=i + 1).column_letter].width = max(14, len(columna) + 4)

    ayuda = libro.create_sheet("Valores permitidos")
    ayuda.append(["Columna", "Valores"])
    ayuda["A1"].font = ayuda["B1"].font = Font(bold=True)
    for columna, valores in valores_permitidos:
        ayuda.append([columna, valores])
    ayuda.column_dimensions["A"].width = 16
    ayuda.column_dimensions["B"].width = 110
    return libro


def plantilla_productos():
    return _plantilla(
        COLUMNAS_PRODUCTOS,
        [
            ["", "Caja Newtype Rising [GD01] (24 sobres)", "Cajas", "GD01", 84990, 6, 3, 1, "24 sobres"],
            ["", "Starter Deck Heroic Beginnings [ST01]", "Mazos de inicio", "", 14990, 10, 5, 2, ""],
        ],
        [
            ("sku", "Vacío = producto nuevo. Con SKU (ej. ET-0001) solo se suma el stock a ese producto."),
            ("categoria", "Nombre de una categoría existente (se crean en el panel: Inventario → Categorías)."),
            ("expansion", "Opcional. Código de una expansión existente (ej. GD01)."),
            ("precio", "Pesos, IVA incluido, sin decimales."),
            ("stock", "Unidades que ENTRAN (se suman al stock actual)."),
            ("stock_minimo / stock_critico", "Opcionales (5 y 2 por defecto). El crítico no puede superar al mínimo."),
        ],
    )


def plantilla_cartas():
    def lista(choices):
        return ", ".join(f"{interno} ({visible})" for interno, visible in choices)

    return _plantilla(
        COLUMNAS_CARTAS,
        [
            ["GD01-001", "", "Gundam", "GD01", "LR", "UNIDAD", "AZUL", "NM", 15000, 2],
            ["GD01-001", "", "Gundam", "GD01", "LR", "UNIDAD", "AZUL", "LP", 12000, 1],
            ["GD01-001", "+", "Gundam", "GD01", "LR", "UNIDAD", "AZUL", "NM", 45000, 1],
        ],
        [
            ("Cada fila", "Una carta (en inglés) en un estado. Si la carta o el estado no existen, se crean."),
            ("variante", "Vacío = Normal. " + lista(Carta.Variante.choices) + ". También acepta + y ++."),
            ("expansion", "Código de una expansión existente (se crean en el panel: Inventario → Expansiones)."),
            ("rareza", lista(Carta.Rareza.choices)),
            ("tipo", lista(Carta.Tipo.choices)),
            ("color", "Opcional. " + lista(Carta.Color.choices)),
            ("estado", lista(StockCarta.Estado.choices)),
            ("precio", "Pesos, IVA incluido. Si el estado ya existe y el precio es distinto, se actualiza (queda en el historial)."),
            ("stock", "Unidades que ENTRAN (se suman al stock actual). Vacío o 0 = solo actualizar precio."),
        ],
    )
