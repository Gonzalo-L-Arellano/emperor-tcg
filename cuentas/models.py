from django.contrib.auth.models import AbstractUser, UserManager
from django.db import models


class UsuarioManager(UserManager):
    def create_superuser(self, username, email=None, password=None, **extra_fields):
        # Todo superusuario creado por consola queda como Administrador
        extra_fields.setdefault("rol", Usuario.Rol.ADMINISTRADOR)
        return super().create_superuser(username, email, password, **extra_fields)


class Usuario(AbstractUser):
    """Usuario del sistema. Hereda usuario, contraseña, nombre, email, etc. de Django."""

    class Rol(models.TextChoices):
        ADMINISTRADOR = "ADMINISTRADOR", "Administrador"
        VENDEDOR = "VENDEDOR", "Vendedor"
        CLIENTE = "CLIENTE", "Cliente"

    rol = models.CharField(max_length=20, choices=Rol.choices, default=Rol.CLIENTE)
    telefono = models.CharField(max_length=15, blank=True)
    fecha_acepta_privacidad = models.DateTimeField(
        null=True, blank=True, help_text="Cuándo aceptó la política de privacidad al registrarse"
    )
    email_verificado = models.BooleanField(
        default=False, help_text="El cliente abrió el enlace de confirmación enviado a su correo"
    )
    # last_name (de Django) es el apellido paterno; el materno va aparte. Los formularios exigen ambos;
    # en la base queda opcional para no romper las cuentas que existían antes del cambio.
    apellido_materno = models.CharField(max_length=150, blank=True)

    objects = UsuarioManager()

    class Meta:
        verbose_name = "Usuario"
        verbose_name_plural = "Usuarios"

    def __str__(self):
        return f"{self.username} ({self.get_rol_display()})"

    def get_full_name(self):
        """Nombre, apellido paterno y materno (Django solo usa nombre y last_name)."""
        return " ".join(parte for parte in (self.first_name, self.last_name, self.apellido_materno) if parte).strip()

    @property
    def falta_apellido_materno(self):
        return bool(self.first_name or self.last_name) and not self.apellido_materno

    def save(self, *args, **kwargs):
        # El personal lo crea el administrador: su correo no se confirma por enlace
        if self.rol != self.Rol.CLIENTE:
            self.email_verificado = True
        super().save(*args, **kwargs)

    @property
    def es_administrador(self):
        return self.rol == self.Rol.ADMINISTRADOR

    @property
    def es_vendedor(self):
        return self.rol == self.Rol.VENDEDOR

    @property
    def es_cliente(self):
        return self.rol == self.Rol.CLIENTE
