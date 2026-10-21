# Emperor TCG

Sistema web para Emperor TCG, tienda de Gundam Card Game: inventario de cartas sueltas y producto sellado, punto de venta, tienda online con retiro en tienda, compra de cartas a clientes, torneos y armado de mazos.

Proyecto de Título — Ingeniería en Informática, INACAP.

## Requisitos

- Python 3.12 o superior
- Git

## Instalación

```bash
git clone <url-del-repositorio>
cd emperor-tcg
python -m venv venv
venv\Scripts\activate          # Windows
# source venv/bin/activate     # Mac / Linux
pip install -r requirements.txt
copy .env.example .env         # Windows (Mac / Linux: cp .env.example .env)
```

Completa `SECRET_KEY` en `.env` y luego:

```bash
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

Pruebas: `python manage.py test`

## Ramas

- `main`: versiones estables (entregas).
- `develop`: integración. Todo cambio entra por Pull Request.
- `gonzalo`, `catalina`, `hugo`: trabajo de cada integrante.
