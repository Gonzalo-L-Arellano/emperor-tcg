from datetime import datetime, time, timedelta

from django.core import mail
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from cuentas.models import Usuario
from inventario.models import Carta, Expansion, MovimientoStock, StockCarta
from inventario.stock import registrar_movimiento

from . import horario
from .forms import CartaBuscadaForm
from .models import CartaBuscada, Cita, Compra, estados_aceptados
from .servicios import CompraError, agendar_cita, cartas_buscadas_vigentes, cerrar_cita, registrar_compra
from config.pruebas import abrir_caja

CLAVE = "clave-segura-123"
NM = StockCarta.Estado.NM
LP = StockCarta.Estado.LP
MP = StockCarta.Estado.MP


def proximo_bloque(numero=0):
    """Un bloque válido y libre para agendar (no depende del día en que corran las pruebas)."""
    return horario.bloques_disponibles(set())[numero]


class DatosCompras(TestCase):
    def setUp(self):
        self.admin = Usuario.objects.create_user("admin1", password=CLAVE, rol=Usuario.Rol.ADMINISTRADOR)
        self.vendedor = Usuario.objects.create_user("vendedor1", password=CLAVE, rol=Usuario.Rol.VENDEDOR)
        self.cliente = Usuario.objects.create_user("cliente1", password=CLAVE, email_verificado=True)
        self.otro = Usuario.objects.create_user("cliente2", password=CLAVE, email_verificado=True)
        expansion = Expansion.objects.create(codigo="GD01", nombre="Newtype Rising")
        self.gundam = Carta.objects.create(
            codigo="GD01-001", nombre="Gundam", expansion=expansion, rareza=Carta.Rareza.RARA, tipo=Carta.Tipo.UNIDAD
        )
        self.gundam_nm = StockCarta.objects.create(carta=self.gundam, estado=NM, precio=15000)
        self.buscada = self.buscar(self.gundam, cantidad=3, porcentaje=80, estado_minimo=LP)

    def buscar(self, carta, cantidad=3, porcentaje=80, estado_minimo=NM, dias=30, **extra):
        return CartaBuscada.objects.create(
            carta=carta, cantidad=cantidad, porcentaje=porcentaje, estado_minimo=estado_minimo,
            vigente_hasta=timezone.now() + timedelta(days=dias), creada_por=self.admin, **extra,
        )

    def agendar(self, cantidad=2, cliente=None, bloque=0):
        return agendar_cita(cliente or self.cliente, proximo_bloque(bloque), [(self.buscada, cantidad)])


# --- C1: cartas buscadas ---


class CartaBuscadaTests(DatosCompras):
    def test_estados_aceptados_y_monto_maximo(self):
        self.assertEqual(estados_aceptados(LP), [NM, LP])
        self.assertEqual(self.buscada.monto_maximo, 12000)  # 80% de $15.000

    def test_oferta_cambia_si_cambia_el_precio_nm(self):
        StockCarta.objects.filter(pk=self.gundam_nm.pk).update(precio=20000)
        buscada = CartaBuscada.objects.get(pk=self.buscada.pk)
        self.assertEqual(buscada.monto_maximo, 16000)

    def test_solo_se_publican_cartas_con_precio_nm(self):
        sin_nm = Carta.objects.create(
            codigo="GD01-012", nombre="Zaku II", expansion=self.gundam.expansion,
            rareza=Carta.Rareza.COMUN, tipo=Carta.Tipo.UNIDAD,
        )
        StockCarta.objects.create(carta=sin_nm, estado=LP, precio=400)
        form = CartaBuscadaForm()
        self.assertIn(self.gundam, form.fields["carta"].queryset)
        self.assertNotIn(sin_nm, form.fields["carta"].queryset)

    def test_validaciones_del_formulario(self):
        datos = {
            "carta": self.gundam.pk, "estado_minimo": NM, "cantidad": 2, "porcentaje": 101,
            "vigente_hasta": (timezone.localtime() - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M"),
        }
        form = CartaBuscadaForm(datos)
        self.assertFalse(form.is_valid())
        self.assertIn("porcentaje", form.errors)
        self.assertIn("vigente_hasta", form.errors)

    def test_publicar_es_solo_del_administrador(self):
        datos = {
            "carta": self.gundam.pk, "estado_minimo": NM, "cantidad": 2, "porcentaje": 70,
            "vigente_hasta": (timezone.localtime() + timedelta(days=7)).strftime("%Y-%m-%dT%H:%M"),
        }
        self.client.force_login(self.vendedor)
        self.assertEqual(self.client.post(reverse("compras:crear_buscada"), datos).status_code, 403)
        self.client.force_login(self.admin)
        self.client.post(reverse("compras:crear_buscada"), datos)
        self.assertEqual(CartaBuscada.objects.filter(creada_por=self.admin).count(), 2)

    def test_vigentes_excluye_retiradas_vencidas_y_completas(self):
        retirada = self.buscar(self.gundam, activa=False)
        vencida = self.buscar(self.gundam)
        CartaBuscada.objects.filter(pk=vencida.pk).update(vigente_hasta=timezone.now() - timedelta(hours=1))
        self.assertEqual(cartas_buscadas_vigentes(), [self.buscada])
        self.assertNotIn(retirada, cartas_buscadas_vigentes())

    def test_pagina_publica_e_inicio_muestran_la_oferta(self):
        respuesta = self.client.get(reverse("compras:se_busca"))
        self.assertContains(respuesta, "Pagamos hasta el 80% de su valor (hasta $12.000 c/u)")
        inicio = self.client.get(reverse("inicio"))
        self.assertContains(inicio, "casa_de_recompensas.sys")
        self.assertContains(inicio, "$12.000")

    def test_inicio_sin_cartas_buscadas_no_muestra_la_seccion(self):
        CartaBuscada.objects.update(activa=False)
        self.assertNotContains(self.client.get(reverse("inicio")), "casa_de_recompensas.sys")


# --- C2: agenda ---


class HorarioTests(TestCase):
    def test_bloques_de_lunes_a_sabado(self):
        lunes = timezone.localdate() + timedelta(days=(7 - timezone.localdate().weekday()))
        bloques = horario.bloques_del_dia(lunes)
        self.assertEqual(len(bloques), 8)
        self.assertEqual((bloques[0].time(), bloques[-1].time()), (time(16, 0), time(19, 30)))
        self.assertEqual(horario.bloques_del_dia(lunes + timedelta(days=6)), [])  # domingo

    def test_bloques_ocupados_no_se_ofrecen(self):
        primero = proximo_bloque()
        self.assertNotIn(primero, horario.bloques_disponibles({primero}))


class AgendaTests(DatosCompras):
    def test_agendar_crea_la_visita_con_sus_cartas(self):
        self.client.force_login(self.cliente)
        datos = {f"cantidad_{self.buscada.pk}": 2, "bloque": timezone.localtime(proximo_bloque()).isoformat()}
        respuesta = self.client.post(reverse("compras:agendar"), datos)
        self.assertRedirects(respuesta, reverse("compras:mis_citas"))
        cita = Cita.objects.get()
        self.assertEqual([(i.carta_buscada, i.cantidad) for i in cita.items.all()], [(self.buscada, 2)])

    def test_debe_traer_al_menos_una_carta(self):
        self.client.force_login(self.cliente)
        datos = {f"cantidad_{self.buscada.pk}": 0, "bloque": timezone.localtime(proximo_bloque()).isoformat()}
        self.client.post(reverse("compras:agendar"), datos)
        self.assertFalse(Cita.objects.exists())

    def test_no_mas_de_lo_que_busca_la_tienda(self):
        with self.assertRaises(CompraError):
            self.agendar(cantidad=4)

    def test_un_cliente_por_bloque_y_una_visita_por_cliente(self):
        self.agendar()
        with self.assertRaises(CompraError):
            self.agendar(cliente=self.otro)  # mismo bloque
        with self.assertRaises(CompraError):
            self.agendar(bloque=1)  # el mismo cliente, otra visita
        self.agendar(cliente=self.otro, bloque=1)

    def test_horario_fuera_de_atencion(self):
        dia = proximo_bloque().date()
        fuera = datetime.combine(dia, time(15, 0), tzinfo=timezone.get_current_timezone())
        with self.assertRaises(CompraError):
            agendar_cita(self.cliente, fuera, [(self.buscada, 1)])

    def test_la_visita_debe_ser_antes_del_vencimiento(self):
        CartaBuscada.objects.filter(pk=self.buscada.pk).update(vigente_hasta=proximo_bloque(2))
        self.buscada.refresh_from_db()
        with self.assertRaises(CompraError):
            self.agendar(bloque=3)

    def test_cliente_cancela_solo_sus_visitas(self):
        cita = self.agendar()
        self.client.force_login(self.otro)
        self.assertRedirects(self.client.post(reverse("compras:cancelar_mi_cita", args=[cita.pk])), reverse("compras:mis_citas"))
        self.client.force_login(self.cliente)
        self.client.post(reverse("compras:cancelar_mi_cita", args=[cita.pk]))
        cita.refresh_from_db()
        self.assertEqual(cita.estado, Cita.Estado.CANCELADA)
        self.agendar(cliente=self.otro)  # el bloque quedó libre

    def test_agenda_es_del_personal(self):
        self.client.force_login(self.cliente)
        self.assertEqual(self.client.get(reverse("compras:agenda")).status_code, 403)
        self.client.force_login(self.vendedor)
        cita = self.agendar()
        self.assertIn(cita, self.client.get(reverse("compras:agenda")).context["proximas"])

    def test_personal_marca_no_asistio(self):
        cita = self.agendar()
        self.client.force_login(self.vendedor)
        self.client.post(reverse("compras:cerrar_cita", args=[cita.pk]), {"estado": "NO_ASISTIO"})
        cita.refresh_from_db()
        self.assertEqual(cita.estado, Cita.Estado.NO_ASISTIO)


# --- C3: tasación y compra ---


class CompraTests(DatosCompras):
    def setUp(self):
        super().setUp()
        self.cita = self.agendar(cantidad=2)
        self.item = self.cita.items.get()
        abrir_caja()  # sin caja abierta no se vende en el local

    def comprar(self, cantidad=2, estado=NM, precio=11000, precio_venta=None):
        return registrar_compra(self.cita, [(self.item, cantidad, estado, precio, precio_venta)], "EFECTIVO", self.vendedor)

    def test_compra_ingresa_al_inventario_y_guarda_el_costo(self):
        compra = self.comprar()
        self.gundam_nm.refresh_from_db()
        self.cita.refresh_from_db()
        self.assertEqual((compra.folio, compra.total), ("C-000001", 22000))
        self.assertEqual(compra.detalles.get().precio_unitario, 11000)
        self.assertEqual(self.gundam_nm.stock, 2)
        movimiento = MovimientoStock.objects.get(tipo=MovimientoStock.Tipo.COMPRA_CLIENTE)
        self.assertEqual((movimiento.cantidad, movimiento.referencia), (2, "C-000001"))
        self.assertEqual(self.cita.estado, Cita.Estado.ATENDIDA)
        self.assertEqual(CartaBuscada.objects.get(pk=self.buscada.pk).cantidad_pendiente, 1)

    def test_estado_nuevo_se_crea_con_su_precio_de_venta(self):
        with self.assertRaises(CompraError):
            self.comprar(estado=LP)  # LP no existe en el inventario y no se indicó precio de venta
        self.comprar(estado=LP, precio=9000, precio_venta=12500)
        lp = StockCarta.objects.get(carta=self.gundam, estado=LP)
        self.assertEqual((lp.precio, lp.stock), (12500, 2))

    def test_no_se_compra_bajo_el_estado_minimo_ni_sobre_el_maximo(self):
        with self.assertRaises(CompraError):
            self.comprar(estado=MP, precio_venta=8000)  # mínimo publicado: LP
        with self.assertRaises(CompraError):
            self.comprar(precio=12001)  # máximo: $12.000
        self.assertFalse(Compra.objects.exists())

    def test_no_se_compra_mas_de_lo_buscado(self):
        with self.assertRaises(CompraError):
            self.comprar(cantidad=4)

    def test_sin_cartas_compradas_no_hay_compra(self):
        with self.assertRaises(CompraError):
            self.comprar(cantidad=0)
        cerrar_cita(self.cita, Cita.Estado.SIN_COMPRA, self.vendedor)
        self.cita.refresh_from_db()
        self.assertEqual((self.cita.estado, self.cita.cerrada_por), (Cita.Estado.SIN_COMPRA, self.vendedor))
        self.assertEqual(self.cita.get_estado_display(), "Atendida sin compra")
        self.assertIsNotNone(self.cita.fecha_cierre)

    def test_con_compra_queda_atendida_por_quien_la_registro(self):
        self.comprar()
        self.cita.refresh_from_db()
        self.assertEqual((self.cita.estado, self.cita.cerrada_por), (Cita.Estado.ATENDIDA, self.vendedor))
        self.assertEqual(self.cita.get_estado_display(), "Atendida con compra")

    def test_atendida_con_compra_solo_al_registrar_la_compra(self):
        with self.assertRaises(CompraError):
            cerrar_cita(self.cita, Cita.Estado.ATENDIDA, self.vendedor)

    def test_agenda_muestra_quien_atendio_o_cerro(self):
        self.client.force_login(self.vendedor)
        self.client.post(reverse("compras:cerrar_cita", args=[self.cita.pk]), {"estado": "SIN_COMPRA"})
        self.cita.refresh_from_db()
        self.assertEqual((self.cita.estado, self.cita.cerrada_por), (Cita.Estado.SIN_COMPRA, self.vendedor))
        respuesta = self.client.get(reverse("compras:agenda"))
        self.assertContains(respuesta, "Atendida sin compra")
        self.assertContains(respuesta, self.vendedor.username)

        otra = self.agendar(bloque=1)
        self.client.force_login(self.cliente)
        self.client.post(reverse("compras:cancelar_mi_cita", args=[otra.pk]))
        otra.refresh_from_db()
        self.assertTrue(otra.cancelada_por_el_cliente)
        self.client.force_login(self.vendedor)
        self.assertContains(self.client.get(reverse("compras:agenda")), "El cliente")

    def test_busqueda_completa_deja_de_mostrarse(self):
        CartaBuscada.objects.filter(pk=self.buscada.pk).update(cantidad=2)
        self.comprar()
        self.assertEqual(cartas_buscadas_vigentes(), [])

    def test_tasar_desde_la_pagina(self):
        self.client.force_login(self.vendedor)
        url = reverse("compras:tasar", args=[self.cita.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        # El cliente trae 2 copias: una fila por copia; aquí solo se compra la primera
        datos = {
            "form-TOTAL_FORMS": 2, "form-INITIAL_FORMS": 2,
            "form-0-comprar": "on", "form-0-estado": NM, "form-0-precio_unitario": 10000,
            "form-1-estado": NM, "form-1-precio_unitario": 10000,
            "medio_pago": "TRANSFERENCIA",
        }
        respuesta = self.client.post(url, datos)
        compra = Compra.objects.get()
        self.assertRedirects(respuesta, reverse("compras:detalle_compra", args=[compra.pk]))
        self.assertEqual((compra.total, compra.medio_pago), (10000, "TRANSFERENCIA"))
        self.assertContains(self.client.get(respuesta.url), "Total pagado: $10.000")

    def test_cada_copia_con_su_estado_y_precio(self):
        """Dos copias de la misma carta tasadas distinto: NM a $11.000 y LP a $8.000 (estado nuevo en el inventario)."""
        self.client.force_login(self.vendedor)
        url = reverse("compras:tasar", args=[self.cita.pk])
        self.assertContains(self.client.get(url), "1 de 2")
        datos = {
            "form-TOTAL_FORMS": 2, "form-INITIAL_FORMS": 2,
            "form-0-comprar": "on", "form-0-estado": NM, "form-0-precio_unitario": 11000,
            "form-1-comprar": "on", "form-1-estado": LP, "form-1-precio_unitario": 8000, "form-1-precio_venta": 12000,
            "medio_pago": "TRANSFERENCIA",
        }
        self.client.post(url, datos)
        compra = Compra.objects.get()
        self.assertEqual(compra.total, 19000)
        detalles = sorted((d.stock_carta.estado, d.cantidad, d.precio_unitario) for d in compra.detalles.all())
        self.assertEqual(detalles, [(LP, 1, 8000), (NM, 1, 11000)])
        lp = StockCarta.objects.get(carta=self.gundam, estado=LP)
        self.assertEqual((lp.stock, lp.precio, lp.costo_promedio), (1, 12000, 8000))

    def test_copias_iguales_se_juntan_y_marcada_sin_pago_avisa(self):
        self.client.force_login(self.vendedor)
        url = reverse("compras:tasar", args=[self.cita.pk])
        base = {"form-TOTAL_FORMS": 2, "form-INITIAL_FORMS": 2, "medio_pago": "TRANSFERENCIA",
                "form-0-comprar": "on", "form-0-estado": NM, "form-1-comprar": "on", "form-1-estado": NM}
        respuesta = self.client.post(url, {**base, "form-0-precio_unitario": 11000, "form-1-precio_unitario": ""})
        self.assertContains(respuesta, "Indica cuánto pagas por esta copia")
        self.client.post(url, {**base, "form-0-precio_unitario": 11000, "form-1-precio_unitario": 11000})
        detalle = Compra.objects.get().detalles.get()  # misma carta, estado y precio: una sola línea
        self.assertEqual((detalle.cantidad, detalle.precio_unitario), (2, 11000))

    def test_tasar_es_del_personal(self):
        self.client.force_login(self.cliente)
        self.assertEqual(self.client.get(reverse("compras:tasar", args=[self.cita.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse("compras:lista_compras")).status_code, 403)


class CorreosCitaTests(DatosCompras):
    def test_correo_al_agendar_y_al_cancelar(self):
        self.cliente.email = "cliente@correo.cl"
        self.cliente.save()
        with self.captureOnCommitCallbacks(execute=True):
            cita = self.agendar()
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("agendada", mail.outbox[0].subject)
        self.assertIn("2 x", mail.outbox[0].body)
        self.assertIn(reverse("compras:mis_citas"), mail.outbox[0].body)

        with self.captureOnCommitCallbacks(execute=True):
            cerrar_cita(cita, Cita.Estado.CANCELADA, self.cliente)
        self.assertEqual(len(mail.outbox), 2)
        self.assertIn("cancelada", mail.outbox[1].subject)

    def test_sin_correo_no_envia_y_atendida_no_avisa(self):
        with self.captureOnCommitCallbacks(execute=True):
            cita = self.agendar()
            cerrar_cita(cita, Cita.Estado.NO_ASISTIO, self.vendedor)
        self.assertEqual(len(mail.outbox), 0)
