from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from config.filtros import estado_pedido
from ventas.actividad import actividad_del_personal, resumen_del_cliente

from .forms import PerfilForm, RegistroClienteForm, VendedorCreacionForm
from .models import Usuario
from .permisos import solo_administrador


# --- Sesión, registro y perfil ---


class IngresarView(auth_views.LoginView):
    """Login de Django. Sin `next`, el personal llega al panel de gestión y el cliente a la tienda."""

    template_name = "cuentas/login.html"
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
            messages.success(request, "¡Bienvenido! Tu cuenta fue creada.")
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
    if request.method == "POST":
        form = PerfilForm(request.POST, instance=request.user)
        if form.is_valid():
            form.save()
            messages.success(request, "Tus datos fueron actualizados.")
            return redirect("cuentas:perfil")
    else:
        form = PerfilForm(instance=request.user)

    return render(request, "cuentas/editar_perfil.html", {"form": form})


# --- Gestión de vendedores (solo administrador) ---


@solo_administrador
def vendedores(request):
    lista = Usuario.objects.filter(rol=Usuario.Rol.VENDEDOR).order_by("-is_active", "username")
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
        form = PerfilForm(request.POST, instance=vendedor)
        if form.is_valid():
            form.save()
            messages.success(request, f"Datos de {vendedor.username} actualizados.")
            return redirect("cuentas:vendedores")
    else:
        form = PerfilForm(instance=vendedor)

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
