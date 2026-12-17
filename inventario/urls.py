from django.urls import path

from . import views

app_name = "inventario"

urlpatterns = [
    # Productos sellados
    path("productos/", views.lista_productos, name="lista_productos"),
    path("productos/exportar/", views.exportar_productos, name="exportar_productos"),
    path("productos/nuevo/", views.crear_producto, name="crear_producto"),
    path("productos/<int:pk>/editar/", views.editar_producto, name="editar_producto"),
    path("productos/<int:pk>/estado/", views.cambiar_estado_producto, name="cambiar_estado_producto"),
    path("productos/<int:pk>/stock/", views.movimiento_producto, name="movimiento_producto"),
    # Cartas sueltas
    path("cartas/", views.lista_cartas, name="lista_cartas"),
    path("cartas/exportar/", views.exportar_cartas, name="exportar_cartas"),
    path("cartas/nueva/", views.crear_carta, name="crear_carta"),
    path("cartas/<int:pk>/", views.detalle_carta, name="detalle_carta"),
    path("cartas/<int:pk>/editar/", views.editar_carta, name="editar_carta"),
    path("cartas/<int:pk>/pausar-venta/", views.pausar_venta_carta, name="pausar_venta_carta"),
    path("cartas/<int:pk>/estado/", views.cambiar_estado_carta, name="cambiar_estado_carta"),
    path("cartas/<int:pk>/agregar-estado/", views.agregar_stock_carta, name="agregar_stock_carta"),
    path("cartas/stock/<int:pk>/precio/", views.cambiar_precio_carta, name="cambiar_precio_carta"),
    path("cartas/stock/<int:pk>/movimiento/", views.movimiento_carta, name="movimiento_carta"),
    path("cartas/precios/", views.historial_precios, name="historial_precios"),
    path("cartas/<int:pk>/precios/", views.historial_precios_carta, name="historial_precios_carta"),
    path("cartas/imagenes/", views.imagenes_cartas, name="imagenes_cartas"),
    # Expansiones y categorías (solo administrador)
    path("expansiones/", views.lista_expansiones, name="lista_expansiones"),
    path("expansiones/nueva/", views.crear_expansion, name="crear_expansion"),
    path("expansiones/<int:pk>/editar/", views.editar_expansion, name="editar_expansion"),
    path("expansiones/<int:pk>/estado/", views.cambiar_estado_expansion, name="cambiar_estado_expansion"),
    path("categorias/", views.lista_categorias, name="lista_categorias"),
    path("categorias/nueva/", views.crear_categoria, name="crear_categoria"),
    path("categorias/<int:pk>/editar/", views.editar_categoria, name="editar_categoria"),
    path("categorias/<int:pk>/estado/", views.cambiar_estado_categoria, name="cambiar_estado_categoria"),
    # Proveedores y recepción de mercadería (solo administrador)
    path("proveedores/", views.lista_proveedores, name="lista_proveedores"),
    path("proveedores/nuevo/", views.crear_proveedor, name="crear_proveedor"),
    path("proveedores/<int:pk>/editar/", views.editar_proveedor, name="editar_proveedor"),
    path("proveedores/<int:pk>/estado/", views.cambiar_estado_proveedor, name="cambiar_estado_proveedor"),
    path("recepciones/", views.lista_recepciones, name="lista_recepciones"),
    path("recepciones/nueva/", views.crear_recepcion, name="crear_recepcion"),
    path("recepciones/<int:pk>/", views.detalle_recepcion, name="detalle_recepcion"),
    # Kardex (solo administrador)
    path("productos/<int:pk>/kardex/", views.kardex_producto, name="kardex_producto"),
    path("cartas/stock/<int:pk>/kardex/", views.kardex_carta, name="kardex_carta"),
    # Aviso de duplicados mientras se llena un formulario
    path("verificar-duplicado/", views.verificar_duplicado, name="verificar_duplicado"),
    # Historial
    path("movimientos/", views.lista_movimientos, name="lista_movimientos"),
    # Apertura de sellado
    path("aperturas/", views.lista_aperturas, name="lista_aperturas"),
    path("aperturas/nueva/", views.crear_apertura, name="crear_apertura"),
    path("aperturas/<int:pk>/", views.detalle_apertura, name="detalle_apertura"),
    # Códigos QR (la página "p/" es pública: a ella lleva el QR)
    path("p/<int:pk>/", views.precio_publico, name="precio_publico"),
    path("qr/", views.seleccionar_qr, name="seleccionar_qr"),
    path("qr/imprimir/", views.imprimir_qr, name="imprimir_qr"),
    # Importación Excel
    path("importar/productos/", views.importar_productos_excel, name="importar_productos"),
    path("importar/cartas/", views.importar_cartas_excel, name="importar_cartas"),
    path("plantillas/productos.xlsx", views.descargar_plantilla_productos, name="plantilla_productos"),
    path("plantillas/cartas.xlsx", views.descargar_plantilla_cartas, name="plantilla_cartas"),
]
