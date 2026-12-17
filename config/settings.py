"""
Configuración del proyecto Emperor TCG.

Los valores sensibles o que cambian entre computadores (clave secreta, DEBUG,
base de datos) se leen desde el archivo .env, que NO se sube al repositorio.
Usa .env.example como plantilla.
"""

import mimetypes
import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent

load_dotenv(BASE_DIR / ".env")


# --- Seguridad ---

SECRET_KEY = os.environ.get("SECRET_KEY", "")

DEBUG = os.environ.get("DEBUG", "False") == "True"

ALLOWED_HOSTS = [host for host in os.environ.get("ALLOWED_HOSTS", "").split(",") if host]

# Dirección pública del sitio (ej. https://emperortcg.cl). Se usa en los códigos QR
# impresos: si queda vacía, se usa la dirección desde la que se abrió la página.
SITIO_URL = os.environ.get("SITIO_URL", "").rstrip("/")

# Cabeceras de seguridad (siempre): el navegador no adivina tipos de archivo, el sitio no se puede
# mostrar dentro de otra página (evita «clickjacking») y no se envía la dirección completa a otros sitios.
SECURE_CONTENT_TYPE_NOSNIFF = True

# En Windows el registro a veces asocia .js con «text/plain»: con nosniff el navegador se niega a ejecutar los
# scripts (validaciones, confirmaciones, filtros). Se fija el tipo correcto para que no dependa del equipo.
mimetypes.add_type("text/javascript", ".js", strict=True)
mimetypes.add_type("text/css", ".css", strict=True)
X_FRAME_OPTIONS = "DENY"
SECURE_REFERRER_POLICY = "same-origin"
SESSION_COOKIE_HTTPONLY = True

# Producción con HTTPS (USAR_HTTPS=True en el .env del servidor). Se deja apagado en local, también al
# presentar con DEBUG=False, porque sin certificado el sitio dejaría de abrir.
USAR_HTTPS = os.environ.get("USAR_HTTPS", "False") == "True"
# Un proxy (Railway, Render, nginx) recibe las visitas: todas llegan con la IP del proxy
DETRAS_DE_PROXY = os.environ.get("DETRAS_DE_PROXY", "False") == "True"
if USAR_HTTPS:
    SECURE_SSL_REDIRECT = True  # http:// se redirige a https://
    SESSION_COOKIE_SECURE = True  # las cookies de sesión y CSRF solo viajan cifradas
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = 60 * 60 * 24 * 30  # el navegador recuerda usar HTTPS por 30 días
    # En servidores donde un proxy recibe el HTTPS (Railway, Render, nginx) e informa el protocolo original
    if DETRAS_DE_PROXY:
        SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
CSRF_TRUSTED_ORIGINS = [origen for origen in os.environ.get("CSRF_TRUSTED_ORIGINS", "").split(",") if origen]


# --- Correos (config/correos.py) ---
# Sin EMAIL_HOST_USER los correos se muestran en la consola del servidor (desarrollo).
# Con Gmail: EMAIL_HOST_USER = la cuenta y EMAIL_HOST_PASSWORD = una "contraseña de aplicación".

EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")
if EMAIL_HOST_USER:
    EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
    EMAIL_HOST = os.environ.get("EMAIL_HOST", "smtp.gmail.com")
    EMAIL_PORT = int(os.environ.get("EMAIL_PORT", "587"))
    EMAIL_USE_TLS = True
else:
    EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"
PASSWORD_RESET_TIMEOUT = 60 * 60 * 24  # el enlace para recuperar la contraseña vence en 24 horas
EMAIL_TIMEOUT = 10  # segundos: si la red bloquea el correo, la página no se queda pegada
DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", f"Emperor TCG <{EMAIL_HOST_USER or 'no-responder@localhost'}>")


# --- Aplicaciones ---

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # Apps del proyecto
    "cuentas",
    "inventario",
    "ventas",
    "torneos",
    "tienda",
    "compras",
    "reportes",
    "gestion",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "config.middleware.NoGuardarPaginasConSesion",  # «Atrás» después de cerrar sesión no muestra la cuenta
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "tienda.context_processors.carrito",
                "gestion.context_processors.panel",
                "config.datos_tienda.contexto",
            ],
            # {% icono "editar" %} disponible en todas las plantillas sin {% load %}
            "builtins": ["config.iconos"],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"


# --- Base de datos ---
# Por defecto SQLite. Para PostgreSQL o MySQL basta con cambiar las
# variables DB_* en el .env (e instalar el conector correspondiente).

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends." + os.environ.get("DB_ENGINE", "sqlite3"),
        "NAME": os.environ.get("DB_NAME", BASE_DIR / "db.sqlite3"),
        "USER": os.environ.get("DB_USER", ""),
        "PASSWORD": os.environ.get("DB_PASSWORD", ""),
        "HOST": os.environ.get("DB_HOST", ""),
        "PORT": os.environ.get("DB_PORT", ""),
    }
}


# --- Usuarios ---

AUTH_USER_MODEL = "cuentas.Usuario"

LOGIN_URL = "cuentas:login"
LOGIN_REDIRECT_URL = "inicio"
LOGOUT_REDIRECT_URL = "inicio"

AUTH_PASSWORD_VALIDATORS = [
    # Reglas propias con mensajes en español (cuentas/validadores_clave.py)
    {"NAME": "cuentas.validadores_clave.LargoMinimoClave"},
    {"NAME": "cuentas.validadores_clave.LetrasYNumerosClave"},
    {"NAME": "cuentas.validadores_clave.DistintaDeTusDatosClave"},
    {"NAME": "cuentas.validadores_clave.NoComunClave"},
]


# --- Idioma y zona horaria ---

LANGUAGE_CODE = "es-cl"
TIME_ZONE = "America/Santiago"
USE_I18N = True
USE_TZ = True


# --- Archivos estáticos y subidos ---

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"

MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
