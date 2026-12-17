# Emperor TCG

Sistema web para Emperor TCG, tienda de Gundam Card Game: inventario de cartas sueltas y producto sellado, punto de venta con cierre de caja, tienda online con pago Webpay y retiro en tienda, compra de cartas a clientes, torneos, lista de deseos, avisos por correo y reportes del dueño.

Proyecto de Título — Ingeniería en Informática, INACAP.

## Requisitos

- Python 3.13
- Git

## Instalación (Windows, PowerShell)

```powershell
git clone <url-del-repositorio>
cd emperor-tcg
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
```

Completa `SECRET_KEY` en `.env` (el archivo explica cómo generarla) y luego:

```powershell
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

Si `venv\Scripts\activate` falla: `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.

## Datos de demostración

Para probar con datos sin tocar tu base de datos, usa una base aparte:

1. En `.env` agrega `DB_NAME=demo.sqlite3`.
2. `python manage.py migrate`
3. `python manage.py cargar_datos_demo`

Usa el catálogo real (las 294 cartas de GD01 y GD02 y el sellado, ver abajo) con una historia de ventas,
caja, torneos, compras a clientes y cambios de precio de los últimos meses. Usuarios creados (clave `Demo12345`):
`admin`, `vendedor` y `cliente1` a `cliente12` (clientes inventados, con correos `@example.com` que no llegan a nadie).
Para volver a tu base, borra la línea `DB_NAME` del `.env`.

## Imágenes de las cartas

En **Cartas sueltas → Imágenes** (administrador) se suben de una vez: un `.zip` o varias imágenes cuyo nombre
empiece con el código de la carta (`GD01-001.png`). Arte alternativo: `GD01-001+` o `GD01-001_p1`; dorado:
`GD01-001++` o `GD01-001_p2`. Las imágenes quedan en la carpeta `media/` (no va en git): en otro computador
se vuelven a subir.

Para bajar de una vez las imágenes oficiales (sitio de Bandai) de las cartas y del producto sellado que no tienen imagen:
`python manage.py descargar_imagenes_cartas` (necesita internet; `--todas` las vuelve a bajar).

## Catálogo real (GD01 y GD02)

`python manage.py cargar_catalogo` carga 227 cartas de Newtype Rising [GD01] y Dual Impact [GD02]
(294 con sus versiones de arte alternativo), producto sellado y una cuenta de cada rol:

| Usuario | Clave | Rol |
|---|---|---|
| `admin` | `Emperor-Admin-2026` | Administrador |
| `vendedor` | `Emperor-Venta-2026` | Vendedor |
| `cliente` | `Emperor-Cliente-2026` | Cliente |

Los precios en pesos son de referencia (precio de mercado en USD con un mínimo por rareza). El sellado
entra con una recepción de un proveedor de ejemplo (costo ≈ 65% del precio), para que los reportes de
ganancia y valor del inventario tengan datos. Cambia estas claves antes de usar el sistema en la tienda real.

## Correos

Sin configuración, los correos se muestran en la consola donde corre el servidor. Para enviarlos por Gmail, agrega al `.env` la cuenta y una contraseña de aplicación (ver `.env.example`).

Recordatorio de torneos (correo a los inscritos el día antes): `python manage.py enviar_recordatorios`. En la tienda se programa una vez al día con el Programador de tareas de Windows.

## Pago con Webpay (ambiente de pruebas)

Tarjeta VISA `4051 8856 0044 6623`, CVV `123`, cualquier fecha futura. Si pide RUT y clave: `11.111.111-1` y `123`.

## Pruebas

```powershell
python manage.py test
```

## Módulos

| App | Qué hace |
|---|---|
| `cuentas` | Usuarios con roles (administrador, vendedor, cliente), registro con confirmación de correo, límite de intentos de ingreso, perfil, vendedores |
| `inventario` | Productos (con código de barras), cartas por estado (solo en inglés), movimientos con causa, costo promedio, kardex, proveedores y recepciones, QR de precios, aperturas, importación Excel |
| `ventas` | POS, ventas web, comprobantes, anulaciones, retiros, reembolsos, cierre de caja |
| `tienda` | Catálogo, carrito, pago Webpay, lista de deseos |
| `compras` | Cartas que busca la tienda, agenda de visitas y compra a clientes |
| `torneos` | Torneos con inscripción en tienda y web, premios y resultados |
| `reportes` | Ventas, más vendidos, compras, ganancia (sellado y cartas), mermas, valor del inventario y regla 70/30 (solo administrador) |

## Ramas

- `main`: versiones estables (entregas).
- `develop`: integración.
- `gonzalo`, `catalina`, `hugo`: trabajo de cada integrante.
