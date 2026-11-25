from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from compras.models import Cita
from cuentas.models import Usuario
from config.excel import Hoja, respuesta_excel
from cuentas.permisos import solo_administrador, solo_personal
from torneos.models import Torneo
from ventas.models import Venta

from . import consultas


@solo_personal
def inicio(request):
    """Primera página del personal al iniciar sesión."""
    contexto = {
        "hoy": consultas.resumen_de_hoy(),
        "agenda": consultas.agenda_de_hoy(),
        "ultimas_ventas": Venta.objects.filter(estado=Venta.Estado.PAGADA)
        .select_related("cliente").order_by("-fecha")[:6],
        "reembolsos": consultas.reembolsos_pendientes().count() if request.user.es_administrador else 0,
    }
    return render(request, "gestion/inicio.html", contexto)


@solo_personal
def clientes(request):
    texto = request.GET.get("q", "").strip()
    contexto = {"clientes": consultas.clientes(texto)[:100], "texto": texto}
    return render(request, "gestion/clientes.html", contexto)


@solo_administrador
def exportar_clientes(request):
    """Clientes (con la búsqueda aplicada) y su resumen de compras. Datos personales: solo administrador."""
    lista = consultas.clientes(request.GET.get("q", "").strip())
    filas = [
        [c.username, c.get_full_name(), c.email, c.telefono, c.date_joined, "Sí" if c.is_active else "No",
         c.cantidad_compras, c.total_comprado, c.ultima_compra]
        for c in lista
    ]
    return respuesta_excel("clientes", [Hoja(
        "Clientes", ["Usuario", "Nombre", "Correo", "Teléfono", "Cliente desde", "Activo",
                     "Compras pagadas", "Total comprado", "Última compra"],
        filas, pesos=["Total comprado"],
    )])


@solo_personal
def detalle_cliente(request, pk):
    cliente = get_object_or_404(Usuario, pk=pk, rol=Usuario.Rol.CLIENTE)
    contexto = {
        "cliente": cliente,
        "resumen": consultas.clientes().get(pk=cliente.pk),
        "ventas": cliente.compras.order_by("-fecha")[:20],
        "citas": cliente.citas.order_by("-fecha_hora").prefetch_related("items__carta_buscada__carta")[:10],
        "compras_tienda": cliente.ventas_a_la_tienda.order_by("-fecha")[:10],
        "inscripciones": cliente.inscripciones.select_related("torneo", "venta").order_by("-torneo__fecha_hora")[:10],
        "deseos": cliente.deseos.select_related("carta").order_by("-fecha"),
        "visitas_pendientes": cliente.citas.filter(estado=Cita.Estado.AGENDADA).count(),
    }
    return render(request, "gestion/detalle_cliente.html", contexto)


@solo_personal
def buscar(request):
    """Buscador del encabezado: un folio exacto abre su ficha; lo demás lista resultados."""
    texto = request.GET.get("q", "").strip()
    if not texto:
        return redirect("gestion:inicio")
    resultado = consultas.buscar(texto)
    if resultado["directo"]:
        url, pk = resultado["directo"]
        return redirect(reverse(url, args=[pk]))
    return render(request, "gestion/buscar.html", {"texto": texto, "busqueda_general": texto, **resultado})


@solo_personal
def torneos(request):
    """Todos los torneos (también finalizados y suspendidos), para gestionarlos."""
    lista = Torneo.objects.select_related("producto_inscripcion").order_by("-fecha_hora")
    return render(request, "gestion/torneos.html", {"torneos": lista})
