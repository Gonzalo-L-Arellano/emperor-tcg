"""Ayudas para las pruebas automáticas (tests.py de cada app)."""

from django.utils import timezone


def abrir_caja(usuario=None, efectivo_inicial=0):
    """Abre la caja de hoy (sin abrirla no se puede vender en el local). Devuelve la AperturaCaja.

    Usa el primer usuario del personal que exista; si no hay ninguno, crea uno solo para esto.
    """
    from cuentas.models import Usuario
    from ventas.models import AperturaCaja

    if usuario is None:
        usuario = Usuario.objects.filter(rol__in=[Usuario.Rol.ADMINISTRADOR, Usuario.Rol.VENDEDOR]).first()
    if usuario is None:
        usuario = Usuario.objects.create_user("caja_pruebas", "caja_pruebas@example.com", None,
                                              rol=Usuario.Rol.ADMINISTRADOR)
    apertura, _ = AperturaCaja.objects.get_or_create(
        fecha=timezone.localdate(), defaults={"efectivo_inicial": efectivo_inicial, "usuario": usuario}
    )
    return apertura
