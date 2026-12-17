from datetime import timedelta
from io import StringIO

from django.core import mail
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from cuentas.models import Usuario
from inventario.models import Categoria, MovimientoStock, Producto, productos_de_tienda
from inventario.stock import registrar_movimiento
from ventas.caja import cerrar_caja
from ventas.models import Venta
from ventas.servicios import confirmar_pago

from .forms import TorneoForm
from .models import Inscripcion, Torneo
from .servicios import (
    TorneoError, actualizar_torneo, calcular_premios, cerrar_inscripciones, crear_torneo, guardar_reparto,
    inscribir_en_tienda, inscribir_web, registrar_resultados, suspender_torneo,
)
from config.pruebas import abrir_caja

CLAVE = "clave-segura-123"
EFECTIVO = Venta.MedioPago.EFECTIVO
Tipo = MovimientoStock.Tipo


class DatosBase(TestCase):
    def setUp(self):
        self.admin = Usuario.objects.create_user("admin1", password=CLAVE, rol=Usuario.Rol.ADMINISTRADOR)
        self.vendedor = Usuario.objects.create_user("vendedor1", password=CLAVE, rol=Usuario.Rol.VENDEDOR)
        self.jugadores = [Usuario.objects.create_user(f"jugador{i}", password=CLAVE) for i in range(1, 6)]

        categoria = Categoria.objects.create(nombre="Booster Pack")
        self.sobre = Producto.objects.create(nombre="Sobre GD01", categoria=categoria, precio=4990)
        registrar_movimiento(self.sobre, Tipo.ENTRADA, 50, self.admin)

        self.torneo = crear_torneo(
            {"nombre": "Torneo semanal", "fecha_hora": timezone.now() + timedelta(days=3), "cupos": 4,
             "premio_producto": self.sobre, "sobres_por_jugador": 2},
            precio=5000, usuario=self.admin,
        )
        guardar_reparto(self.torneo, [50, 30, 20])

    def inscribir(self, jugador):
        return inscribir_en_tienda(self.torneo, self.vendedor, EFECTIVO, jugador=jugador)

    def recargar(self):
        self.torneo.refresh_from_db()
        self.torneo.producto_inscripcion.refresh_from_db()
        self.sobre.refresh_from_db()


# --- Creación y cupos ---


class CrearTorneoTests(DatosBase):
    def setUp(self):
        super().setUp()
        abrir_caja()  # sin caja abierta no se vende en el local

    def test_crea_producto_de_inscripcion_con_cupos(self):
        producto = self.torneo.producto_inscripcion
        self.assertEqual((producto.precio, producto.stock), (5000, 4))
        self.assertEqual(self.torneo.cupos_disponibles, 4)

    def test_producto_de_inscripcion_no_aparece_en_la_tienda(self):
        self.assertNotIn(self.torneo.producto_inscripcion, productos_de_tienda())
        self.assertIn(self.sobre, productos_de_tienda())

    def test_reparto_debe_sumar_100(self):
        with self.assertRaises(TorneoError):
            guardar_reparto(self.torneo, [50, 30])

    def test_cambiar_cupos_y_precio(self):
        self.inscribir(self.jugadores[0])
        actualizar_torneo(self.torneo, cupos=10, precio=6000, usuario=self.admin)
        self.recargar()
        self.assertEqual((self.torneo.cupos, self.torneo.cupos_disponibles, self.torneo.precio_inscripcion), (10, 9, 6000))

    def test_no_baja_cupos_bajo_los_inscritos(self):
        self.inscribir(self.jugadores[0])
        self.inscribir(self.jugadores[1])
        with self.assertRaises(TorneoError):
            actualizar_torneo(self.torneo, cupos=1, precio=5000, usuario=self.admin)


class InscripcionTests(DatosBase):
    def setUp(self):
        super().setUp()
        abrir_caja()  # sin caja abierta no se vende en el local

    def test_inscripcion_en_tienda_cobra_y_descuenta_cupo(self):
        inscripcion = self.inscribir(self.jugadores[0])
        self.recargar()
        self.assertEqual(self.torneo.cupos_disponibles, 3)
        self.assertEqual((inscripcion.venta.total, inscripcion.venta.estado), (5000, Venta.Estado.PAGADA))
        self.assertEqual(inscripcion.venta.cliente, self.jugadores[0])

    def test_jugador_sin_cuenta(self):
        inscripcion = inscribir_en_tienda(self.torneo, self.vendedor, EFECTIVO, nombre_jugador="Pedro", id_bandai="123")
        self.assertEqual((inscripcion.nombre, inscripcion.id_bandai), ("Pedro", "123"))

    def test_sin_jugador_es_error(self):
        with self.assertRaises(TorneoError):
            inscribir_en_tienda(self.torneo, self.vendedor, EFECTIVO)

    def test_no_se_inscribe_dos_veces(self):
        self.inscribir(self.jugadores[0])
        with self.assertRaises(TorneoError):
            self.inscribir(self.jugadores[0])

    def test_sin_cupos(self):
        for jugador in self.jugadores[:4]:
            self.inscribir(jugador)
        with self.assertRaises(TorneoError):
            self.inscribir(self.jugadores[4])
        self.assertEqual(Venta.objects.count(), 4)

    def test_inscripcion_entra_al_cierre_de_caja(self):
        self.inscribir(self.jugadores[0])
        cierre = cerrar_caja(self.vendedor, efectivo_contado=5000)
        self.assertEqual((cierre.total_efectivo, cierre.diferencia), (5000, 0))

    def test_con_caja_cerrada_no_inscribe_en_tienda(self):
        cerrar_caja(self.vendedor, efectivo_contado=0)
        with self.assertRaises(TorneoError):
            self.inscribir(self.jugadores[0])

    def test_inscripcion_web_toma_cupo_al_pagar(self):
        inscripcion = inscribir_web(self.torneo, self.jugadores[0])
        self.recargar()
        self.assertEqual(self.torneo.cupos_disponibles, 4)  # pendiente: aún no ocupa cupo
        self.assertEqual(self.torneo.inscripciones_pagadas().count(), 0)
        self.assertTrue(confirmar_pago(inscripcion.venta))
        self.recargar()
        self.assertEqual(self.torneo.cupos_disponibles, 3)
        self.assertEqual(list(self.torneo.inscripciones_pagadas()), [inscripcion])

    def test_pago_web_sin_cupo_queda_para_reembolso(self):
        inscripcion = inscribir_web(self.torneo, self.jugadores[4])
        for jugador in self.jugadores[:4]:
            self.inscribir(jugador)
        self.assertFalse(confirmar_pago(inscripcion.venta))
        inscripcion.venta.refresh_from_db()
        self.assertTrue(inscripcion.venta.requiere_reembolso)

    def test_no_inscribe_con_inscripciones_cerradas(self):
        cerrar_inscripciones(self.torneo, self.admin)
        with self.assertRaises(TorneoError):
            self.inscribir(self.jugadores[0])


# --- Premios, resultados y suspensión ---


class PremiosTests(DatosBase):
    def setUp(self):
        super().setUp()
        abrir_caja()  # sin caja abierta no se vende en el local

    def test_calcular_premios(self):
        self.assertEqual(calcular_premios(15, {1: 50, 2: 30, 3: 20}, {1, 2, 3}), {1: 8, 2: 4, 3: 3})
        # Posición 3 vacía: su parte va al 1°
        self.assertEqual(calcular_premios(10, {1: 50, 2: 30, 3: 20}, {1, 2}), {1: 7, 2: 3})
        self.assertEqual(calcular_premios(0, {1: 100}, {1}), {1: 0})

    def test_cerrar_aparta_premios_del_inventario(self):
        for jugador in self.jugadores[:3]:
            self.inscribir(jugador)
        cerrar_inscripciones(self.torneo, self.admin)
        self.recargar()
        self.assertEqual((self.torneo.estado, self.torneo.premios_apartados), (Torneo.Estado.CERRADO, 6))
        self.assertEqual(self.sobre.stock, 44)
        movimiento = self.sobre.movimientos.get(tipo=Tipo.PREMIO_TORNEO)
        self.assertEqual(movimiento.referencia, self.torneo.codigo)

    def test_cerrar_sin_stock_de_premios_no_cierra(self):
        for jugador in self.jugadores[:4]:
            self.inscribir(jugador)
        registrar_movimiento(self.sobre, Tipo.SALIDA, 45, self.admin)  # quedan 5, se necesitan 8
        with self.assertRaises(TorneoError):
            cerrar_inscripciones(self.torneo, self.admin)
        self.recargar()
        self.assertEqual((self.torneo.estado, self.sobre.stock), (Torneo.Estado.ABIERTO, 5))

    def test_registrar_resultados_reparte_premios(self):
        inscripciones = [self.inscribir(jugador) for jugador in self.jugadores[:4]]  # 8 sobres
        cerrar_inscripciones(self.torneo, self.admin)
        registrar_resultados(self.torneo, {inscripciones[2].pk: 1, inscripciones[0].pk: 2, inscripciones[1].pk: 3})
        premios = {i.pk: (i.posicion, i.premio_sobres) for i in Inscripcion.objects.all()}
        self.assertEqual(premios[inscripciones[2].pk], (1, 5))  # 4 + resto 1
        self.assertEqual(premios[inscripciones[0].pk], (2, 2))
        self.assertEqual(premios[inscripciones[1].pk], (3, 1))
        self.assertEqual(premios[inscripciones[3].pk], (None, 0))
        self.recargar()
        self.assertEqual(self.torneo.estado, Torneo.Estado.FINALIZADO)

    def test_resultados_invalidos(self):
        a, b = self.inscribir(self.jugadores[0]), self.inscribir(self.jugadores[1])
        cerrar_inscripciones(self.torneo, self.admin)
        for posiciones in ({a.pk: 1, b.pk: 1}, {a.pk: 2}, {a.pk: 0}, {9999: 1}):
            with self.assertRaises(TorneoError):
                registrar_resultados(self.torneo, posiciones)

    def test_suspender_anula_y_devuelve_premios(self):
        en_tienda = self.inscribir(self.jugadores[0])
        web = inscribir_web(self.torneo, self.jugadores[1])
        confirmar_pago(web.venta)
        cerrar_inscripciones(self.torneo, self.admin)
        suspender_torneo(self.torneo, self.admin, "Corte de luz")

        self.recargar()
        en_tienda.venta.refresh_from_db()
        web.venta.refresh_from_db()
        self.assertEqual(self.torneo.estado, Torneo.Estado.SUSPENDIDO)
        # Las dos quedan en «Reembolsos» para registrar cómo se devolvió el dinero a cada jugador
        self.assertEqual((en_tienda.venta.estado, en_tienda.venta.requiere_reembolso), (Venta.Estado.ANULADA, True))
        self.assertEqual((web.venta.estado, web.venta.requiere_reembolso), (Venta.Estado.ANULADA, True))
        self.assertEqual(self.sobre.stock, 50)
        self.assertEqual(self.torneo.premios_apartados, 0)

    def test_no_se_suspende_un_torneo_finalizado(self):
        cerrar_inscripciones(self.torneo, self.admin)
        registrar_resultados(self.torneo, {})
        with self.assertRaises(TorneoError):
            suspender_torneo(self.torneo, self.admin, "x")


# --- Vistas y permisos ---


class VistasTorneoTests(DatosBase):
    def setUp(self):
        super().setUp()
        abrir_caja()  # sin caja abierta no se vende en el local

    def test_paginas_publicas(self):
        self.assertContains(self.client.get(reverse("torneos:lista_torneos")), "Torneo semanal")
        respuesta = self.client.get(reverse("torneos:detalle_torneo", args=[self.torneo.pk]))
        self.assertContains(respuesta, "$5.000")
        self.assertContains(respuesta, "50%")

    def test_suspendidos_no_se_muestran_al_publico(self):
        suspender_torneo(self.torneo, self.admin, "x")
        self.assertNotContains(self.client.get(reverse("torneos:lista_torneos")), "Torneo semanal")

    def test_permisos(self):
        urls_admin = [reverse("torneos:crear_torneo"), reverse("torneos:editar_torneo", args=[self.torneo.pk]),
                      reverse("torneos:suspender_torneo", args=[self.torneo.pk])]
        gestionar = reverse("torneos:gestionar_torneo", args=[self.torneo.pk])
        self.client.force_login(self.jugadores[0])
        self.assertEqual(self.client.get(gestionar).status_code, 403)
        self.client.force_login(self.vendedor)
        self.assertEqual(self.client.get(gestionar).status_code, 200)
        for url in urls_admin:
            self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.post(reverse("torneos:cerrar_inscripciones", args=[self.torneo.pk])).status_code, 403)

    def test_vendedor_inscribe_desde_la_vista(self):
        self.client.force_login(self.vendedor)
        url = reverse("torneos:inscribir", args=[self.torneo.pk])
        respuesta = self.client.post(url, {"usuario": "JUGADOR1", "medio_pago": "DEBITO"})
        self.assertRedirects(respuesta, reverse("torneos:gestionar_torneo", args=[self.torneo.pk]))
        self.assertEqual(Inscripcion.objects.get().jugador, self.jugadores[0])
        respuesta = self.client.post(url, {"usuario": "noexiste", "medio_pago": "EFECTIVO"})
        self.assertContains(respuesta, "No existe el usuario")
        respuesta = self.client.post(url, {"medio_pago": "EFECTIVO"})
        self.assertContains(respuesta, "Indica el jugador")

    def test_admin_crea_torneo_desde_la_vista(self):
        self.client.force_login(self.admin)
        futura = (timezone.localtime() + timedelta(days=20)).strftime("%Y-%m-%dT18:00")
        datos = {"nombre": "Liga", "fecha_hora": futura, "formato": "Estándar", "descripcion": "",
                 "cupos": 16, "premio_producto": self.sobre.pk, "sobres_por_jugador": 1, "precio": 3000,
                 "reparto_1": 60, "reparto_2": 40}
        respuesta = self.client.post(reverse("torneos:crear_torneo"), datos)
        torneo = Torneo.objects.get(nombre="Liga")
        self.assertRedirects(respuesta, reverse("torneos:gestionar_torneo", args=[torneo.pk]))
        self.assertEqual((torneo.cupos_disponibles, torneo.precio_inscripcion), (16, 3000))
        self.assertEqual(list(torneo.reparto.values_list("porcentaje", flat=True)), [60, 40])

        datos.update(nombre="Mala", reparto_2=10)
        respuesta = self.client.post(reverse("torneos:crear_torneo"), datos)
        self.assertContains(respuesta, "debe sumar 100%")

    def test_admin_edita_cupos(self):
        self.client.force_login(self.admin)
        datos = {"nombre": "Torneo semanal", "fecha_hora": "2026-12-20T18:00", "formato": "Estándar", "descripcion": "",
                 "cupos": 8, "premio_producto": self.sobre.pk, "sobres_por_jugador": 2, "precio": 5000,
                 "reparto_1": 50, "reparto_2": 30, "reparto_3": 20}
        self.client.post(reverse("torneos:editar_torneo", args=[self.torneo.pk]), datos)
        self.recargar()
        self.assertEqual((self.torneo.cupos, self.torneo.cupos_disponibles), (8, 8))

    def test_flujo_cierre_y_resultados_desde_vistas(self):
        a, b = self.inscribir(self.jugadores[0]), self.inscribir(self.jugadores[1])
        self.client.force_login(self.admin)
        self.client.post(reverse("torneos:cerrar_inscripciones", args=[self.torneo.pk]))
        self.client.post(reverse("torneos:registrar_resultados", args=[self.torneo.pk]),
                         {f"pos_{a.pk}": "2", f"pos_{b.pk}": "1"})
        self.recargar()
        self.assertEqual(self.torneo.estado, Torneo.Estado.FINALIZADO)
        respuesta = self.client.get(reverse("torneos:detalle_torneo", args=[self.torneo.pk]))
        self.assertContains(respuesta, "Resultados")

    def test_productos_de_inscripcion_no_salen_en_pos_ni_inventario(self):
        self.client.force_login(self.vendedor)
        respuesta = self.client.get(reverse("ventas:pos"), {"busqueda": "Inscripción"})
        self.assertEqual(list(respuesta.context["productos"]), [])
        respuesta = self.client.get(reverse("inventario:lista_productos"))
        self.assertNotIn(self.torneo.producto_inscripcion, list(respuesta.context["pagina"]))
        self.client.post(reverse("ventas:pos_agregar"),
                         {"tipo": "producto", "item_id": self.torneo.producto_inscripcion.pk, "cantidad": 1})
        self.assertFalse(self.client.session.get("carrito_pos"))


class YaInscritoTests(DatosBase):
    def setUp(self):
        super().setUp()
        abrir_caja()  # sin caja abierta no se vende en el local

    def test_tarjeta_y_ficha_dicen_ya_inscrito(self):
        inscribir_en_tienda(self.torneo, self.vendedor, Venta.MedioPago.EFECTIVO, jugador=self.jugadores[0])
        self.client.force_login(self.jugadores[0])
        for url in (reverse("torneos:lista_torneos"), reverse("inicio")):
            respuesta = self.client.get(url)
            self.assertContains(respuesta, "Ya inscrito", msg_prefix=url)
            self.assertNotContains(respuesta, "Inscribirme<span", msg_prefix=url)
        self.assertContains(self.client.get(reverse("torneos:detalle_torneo", args=[self.torneo.pk])), "Ya estás inscrito")
        # Con inscripciones cerradas sigue diciendo que está inscrito
        Torneo.objects.filter(pk=self.torneo.pk).update(estado=Torneo.Estado.CERRADO)
        self.assertContains(self.client.get(reverse("torneos:detalle_torneo", args=[self.torneo.pk])), "Ya estás inscrito")

    def test_otro_cliente_y_visitante_ven_inscribirme(self):
        inscribir_en_tienda(self.torneo, self.vendedor, Venta.MedioPago.EFECTIVO, jugador=self.jugadores[0])
        self.assertNotContains(self.client.get(reverse("torneos:lista_torneos")), "Ya inscrito")
        otro = Usuario.objects.create_user("otro", password="x", email_verificado=True)
        self.client.force_login(otro)
        respuesta = self.client.get(reverse("torneos:lista_torneos"))
        self.assertNotContains(respuesta, "Ya inscrito")
        self.assertContains(respuesta, "Inscribirme")


class RecordatorioTests(DatosBase):
    def setUp(self):
        super().setUp()
        abrir_caja()  # sin caja abierta no se vende en el local

    def test_recuerda_una_sola_vez_a_los_inscritos_de_manana(self):
        manana = timezone.localtime() + timedelta(days=1)
        Torneo.objects.filter(pk=self.torneo.pk).update(fecha_hora=manana)
        self.jugadores[0].email = "j1@correo.cl"
        self.jugadores[0].save()
        self.inscribir(self.jugadores[0])
        self.inscribir(self.jugadores[1])  # sin correo
        anulada = self.inscribir(self.jugadores[2])
        self.jugadores[2].email = "j3@correo.cl"
        self.jugadores[2].save()
        from ventas.servicios import anular_venta
        anular_venta(anulada.venta, self.admin, "se retiró")

        call_command("enviar_recordatorios", stdout=StringIO())
        self.assertEqual([correo.to for correo in mail.outbox], [["j1@correo.cl"]])
        self.assertIn("Torneo semanal", mail.outbox[0].subject)

        call_command("enviar_recordatorios", stdout=StringIO())
        self.assertEqual(len(mail.outbox), 1)

    def test_no_recuerda_torneos_de_otro_dia(self):
        self.jugadores[0].email = "j1@correo.cl"
        self.jugadores[0].save()
        self.inscribir(self.jugadores[0])
        call_command("enviar_recordatorios", stdout=StringIO())
        self.assertEqual(len(mail.outbox), 0)


class CorreoInscripcionWebTests(DatosBase):
    def test_correo_de_inscripcion_confirmada(self):
        self.jugadores[0].email = "j1@correo.cl"
        self.jugadores[0].save()
        inscripcion = inscribir_web(self.torneo, self.jugadores[0])
        with self.captureOnCommitCallbacks(execute=True):
            confirmar_pago(inscripcion.venta)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("inscripción al torneo «Torneo semanal» está confirmada", mail.outbox[0].body)


class ValidacionesTorneoTests(DatosBase):
    def datos(self, **cambios):
        datos = {"nombre": "Liga", "fecha_hora": (timezone.localtime() + timedelta(days=5)).strftime("%Y-%m-%dT%H:%M"),
                 "formato": "Estándar", "descripcion": "", "cupos": 16, "premio_producto": "",
                 "sobres_por_jugador": 0, "precio": 3000}
        datos.update(cambios)
        return datos

    def test_fecha_pasada_cupos_y_precio_fuera_de_rango(self):
        self.client.force_login(self.admin)
        url = reverse("torneos:crear_torneo")
        ayer = (timezone.localtime() - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")
        self.assertContains(self.client.post(url, self.datos(fecha_hora=ayer)), "La fecha del torneo debe ser futura")
        self.assertContains(self.client.post(url, self.datos(cupos=1000)), "Máximo 512 cupos")
        self.assertContains(self.client.post(url, self.datos(precio=99_999_999)), "10000000")
        self.assertFalse(Torneo.objects.filter(nombre="Liga").exists())

    def test_editar_sin_cambiar_la_fecha_no_la_revalida(self):
        Torneo.objects.filter(pk=self.torneo.pk).update(fecha_hora=timezone.now() - timedelta(hours=1))
        self.torneo.refresh_from_db()
        form = TorneoForm(
            self.datos(nombre="Torneo semanal (editado)",
                       fecha_hora=timezone.localtime(self.torneo.fecha_hora).strftime("%Y-%m-%dT%H:%M")),
            instance=self.torneo,
        )
        self.assertNotIn("fecha_hora", form.errors)

    def test_nombre_de_jugador_sin_cuenta(self):
        self.client.force_login(self.vendedor)
        respuesta = self.client.post(reverse("torneos:inscribir", args=[self.torneo.pk]),
                                     {"nombre_jugador": "Juan123", "medio_pago": "EFECTIVO"})
        self.assertContains(respuesta, "solo puede tener letras")

    def test_formato_de_la_lista_u_otro_escrito(self):
        """Retroalimentación TO: el formato se elige de una lista; «Otro» pide escribirlo."""
        form = TorneoForm(self.datos(formato="OTRO", formato_otro="Draft por equipos"))
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["formato"], "Draft por equipos")
        self.assertIn("formato_otro", TorneoForm(self.datos(formato="OTRO")).errors)
        self.assertIn("formato", TorneoForm(self.datos(formato="Inventado")).errors)
        Torneo.objects.filter(pk=self.torneo.pk).update(formato="Liga 2v2")
        self.torneo.refresh_from_db()
        editar = TorneoForm(instance=self.torneo)  # al editar, un formato escrito vuelve a «Otro»
        self.assertEqual((editar.initial["formato"], editar.initial["formato_otro"]), ("OTRO", "Liga 2v2"))

    def test_suspender_con_motivo_de_la_lista(self):
        self.client.force_login(self.admin)
        url = reverse("torneos:suspender_torneo", args=[self.torneo.pk])
        self.assertContains(self.client.post(url, {"motivo": "OTRO", "detalle": ""}), "Explica el motivo")
        self.client.post(url, {"motivo": "Pocos inscritos", "detalle": "Solo 2 jugadores"})
        self.torneo.refresh_from_db()
        self.assertEqual((self.torneo.estado, self.torneo.motivo_suspension),
                         (Torneo.Estado.SUSPENDIDO, "Pocos inscritos: Solo 2 jugadores"))
