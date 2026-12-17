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
