from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils.encoding import force_str
from django.utils.http import urlsafe_base64_decode
from django.views.decorators.http import require_POST

from config.filtros import estado_pedido
from ventas.actividad import actividad_del_personal, resumen_del_cliente

from .forms import (
    CambiarClaveForm, IngresarForm, PerfilForm, PerfilVendedorForm, RegistroClienteForm, VendedorCreacionForm,
    VendedorEdicionForm,
)
from .models import Usuario
from .permisos import solo_administrador
from .seguridad import enviar_verificacion, token_verificacion


# --- Sesión, registro y perfil ---


class CambiarClaveView(auth_views.PasswordChangeView):
    form_class = CambiarClaveForm
    template_name = "cuentas/cambiar_clave.html"
    success_url = reverse_lazy("cuentas:perfil")

    def form_valid(self, form):
        respuesta = super().form_valid(form)
        messages.success(self.request, "Tu contraseña fue cambiada. Úsala la próxima vez que ingreses.")
        return respuesta


class IngresarView(auth_views.LoginView):
    """Login de Django. Sin `next`, el personal llega al panel de gestión y el cliente a la tienda."""

    template_name = "cuentas/login.html"
    authentication_form = IngresarForm
    redirect_authenticated_user = True

    def get_default_redirect_url(self):
        usuario = self.request.user
        if usuario.es_administrador or usuario.es_vendedor:
            return reverse("gestion:inicio")
        return super().get_default_redirect_url()



def registro(request):
    if request.user.is_authenticated:
        return redirect("inicio")

    if request.method == "POST":
        form = RegistroClienteForm(request.POST)
        if form.is_valid():
            usuario = form.save()
            login(request, usuario)
            if enviar_verificacion(usuario):
                messages.success(request, f"¡Bienvenido! Te enviamos un enlace a {usuario.email} para confirmar tu correo.")
            else:
                messages.warning(request, "¡Bienvenido! No pudimos enviarte el correo de confirmación; pide otro desde tu perfil.")
            return redirect("inicio")
    else:
        form = RegistroClienteForm()

    return render(request, "cuentas/registro.html", {"form": form})


@login_required
def perfil(request):
    usuario = request.user
    if usuario.es_administrador or usuario.es_vendedor:
        contexto = {"actividad": actividad_del_personal(usuario)}
    else:
        contexto = {"resumen": resumen_del_cliente(usuario)}
    return render(request, "cuentas/perfil.html", contexto)


@login_required
def editar_perfil(request):
    # Siempre se edita el usuario de la sesión: no se recibe un id por URL
    clase_form = PerfilVendedorForm if request.user.es_vendedor else PerfilForm
    nombres_actuales = (request.user.first_name, request.user.last_name, request.user.apellido_materno)
    if request.method == "POST":
        form = clase_form(request.POST, instance=request.user)
        if form.is_valid():
            usuario = form.save(commit=False)
            if usuario.es_vendedor and form.cambia_nombre():
                if not _pedir_cambio_de_nombre(request, form, nombres_actuales):
                    return render(request, "cuentas/editar_perfil.html", {"form": form})
                # El nombre no cambia hasta que el administrador apruebe: se guarda el resto
                usuario.first_name, usuario.last_name, usuario.apellido_materno = nombres_actuales
            cambio_correo = "email" in form.changed_data and usuario.es_cliente
            if cambio_correo:
                usuario.email_verificado = False  # el correo nuevo se confirma de nuevo
            usuario.save()
            if cambio_correo and enviar_verificacion(usuario):
                messages.success(request, f"Tus datos fueron actualizados. Te enviamos un enlace a {usuario.email} para confirmar el correo nuevo.")
            else:
                messages.success(request, "Tus datos fueron actualizados.")
            return redirect("cuentas:perfil")
    else:
        form = clase_form(instance=request.user)

    return render(request, "cuentas/editar_perfil.html", {"form": form})


def _pedir_cambio_de_nombre(request, form, nombres_actuales):
    """Vendedor: el cambio de nombre se envía como solicitud al administrador. Devuelve False si no se pudo."""
    from gestion.solicitudes import SolicitudError, solicitar_cambio_datos

    datos = form.cleaned_data
    vendedor = Usuario.objects.get(pk=request.user.pk)  # con los nombres actuales (el form ya cambió la instancia)
    try:
        solicitud = solicitar_cambio_datos(
            vendedor, datos["first_name"], datos["last_name"], datos["apellido_materno"], datos["motivo_cambio"]
        )
    except SolicitudError as error:
        form.add_error(None, str(error))
        request.user.first_name, request.user.last_name, request.user.apellido_materno = nombres_actuales
        return False
    messages.info(request, f"Tu cambio de nombre quedó como solicitud {solicitud.folio}: lo aplicará el administrador al aprobarlo.")
    return True


# --- Verificación del correo ---


def verificar_correo(request, uidb64, token):
    """Enlace del correo de confirmación. Se abre con GET (desde el correo) y solo marca el correo como
    verificado si el token es válido; repetirlo no cambia nada."""
    try:
        usuario = Usuario.objects.get(pk=force_str(urlsafe_base64_decode(uidb64)))
    except (ValueError, TypeError, OverflowError, Usuario.DoesNotExist):
        usuario = None
    if usuario is not None and usuario.email_verificado:
        messages.info(request, "Tu correo ya estaba confirmado.")
    elif usuario is not None and token_verificacion.check_token(usuario, token):
        usuario.email_verificado = True
        usuario.save(update_fields=["email_verificado"])
        messages.success(request, "¡Listo! Tu correo quedó confirmado.")
    else:
        messages.error(request, "El enlace no es válido o ya venció. Ingresa y pide uno nuevo.")
        return redirect("cuentas:verificacion_pendiente" if request.user.is_authenticated else "cuentas:login")
    return redirect("cuentas:perfil" if request.user.is_authenticated else "cuentas:login")


@login_required
def verificacion_pendiente(request):
    """Aviso para confirmar el correo, con el botón para reenviar el enlace (máximo uno por minuto)."""
    usuario = request.user
    if usuario.email_verificado:
        return redirect("cuentas:perfil")
    if request.method == "POST":
        clave = f"reenvio-verificacion:{usuario.pk}"
        if cache.get(clave):
            messages.warning(request, "Ya te enviamos un enlace hace poco. Espera un minuto antes de pedir otro.")
        elif enviar_verificacion(usuario):
            cache.set(clave, True, 60)
            messages.success(request, f"Te enviamos un enlace nuevo a {usuario.email}.")
        else:
            messages.error(request, "No pudimos enviar el correo. Revisa que tu correo esté bien escrito en tu perfil.")
        return redirect("cuentas:verificacion_pendiente")
    return render(request, "cuentas/verificacion_pendiente.html")


# --- Gestión de vendedores (solo administrador) ---


@solo_administrador
def vendedores(request):
    lista = Usuario.objects.filter(rol=Usuario.Rol.VENDEDOR).order_by("-is_active", "username")
    de_confianza = set(
        Usuario.objects.filter(
            rol=Usuario.Rol.VENDEDOR, user_permissions__codename="imprimir_qr",
            user_permissions__content_type__app_label="inventario",
        ).values_list("pk", flat=True)
    )
    for vendedor in lista:
        vendedor.de_confianza = vendedor.pk in de_confianza
    return render(request, "cuentas/vendedores.html", {"vendedores": lista})


@solo_administrador
def crear_vendedor(request):
    if request.method == "POST":
        form = VendedorCreacionForm(request.POST)
        if form.is_valid():
            vendedor = form.save()
            messages.success(request, f"Vendedor {vendedor.username} creado.")
            return redirect("cuentas:vendedores")
    else:
        form = VendedorCreacionForm()

    return render(request, "cuentas/vendedor_form.html", {"form": form, "titulo": "Nuevo vendedor"})


@solo_administrador
def editar_vendedor(request, pk):
    vendedor = get_object_or_404(Usuario, pk=pk, rol=Usuario.Rol.VENDEDOR)

    if request.method == "POST":
        form = VendedorEdicionForm(request.POST, instance=vendedor)
        if form.is_valid():
            form.save()
            messages.success(request, f"Datos de {vendedor.username} actualizados.")
            return redirect("cuentas:vendedores")
    else:
        form = VendedorEdicionForm(instance=vendedor)

    titulo = f"Editar vendedor: {vendedor.username}"
    return render(request, "cuentas/vendedor_form.html", {"form": form, "titulo": titulo})


@solo_administrador
@require_POST
def cambiar_estado_vendedor(request, pk):
    """Activa o desactiva. No se borra para conservar su historial de ventas."""
    vendedor = get_object_or_404(Usuario, pk=pk, rol=Usuario.Rol.VENDEDOR)
    vendedor.is_active = estado_pedido(request, vendedor.is_active)
    vendedor.save(update_fields=["is_active"])

    estado = "activado" if vendedor.is_active else "desactivado"
    messages.success(request, f"Vendedor {vendedor.username} {estado}.")
    return redirect("cuentas:vendedores")
