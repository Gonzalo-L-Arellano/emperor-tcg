from django.apps import AppConfig


class TiendaConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "tienda"

    def ready(self):
        from . import signals  # noqa: F401  (registra el aviso de la lista de deseos)
