import os
import shutil
import sys
import tempfile
from datetime import date
from unittest import mock

from django.contrib.auth.models import Group, User
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.urls import reverse

from referencias.models import Contenedor, GuiaBL, Referencia

from .estados import actualizar_datos, faltantes_para_lista, transicionar
from .iso6346 import (
    calcular_fecha_limite,
    digito_verificador,
    normalizar_bl,
    normalizar_contenedor,
    validar_iso6346,
)
from .jobs import vacios_detectar_sin_aviso
from .models import CorreoEntrante, Naviera, Patio, PreAltaEvento, PreAltaVacio

HOY = date(2026, 12, 11)
MEDIA_TMP = tempfile.mkdtemp(prefix='vacios_test_media_')


def contenedor_valido(prefijo, serie):
    """Arma un numero ISO 6346 valido: prefijo de 4 letras + serie de 6 digitos."""
    base = f'{prefijo}{serie:06d}'
    return base + str(digito_verificador(base))


def crear_ref(num_refe, pagada=True, rectificacion=False, arribo=date(2026, 12, 1), pago=date(2026, 12, 5)):
    return Referencia.objects.create(
        num_refe=num_refe,
        patente='1656',
        prefijo='LCRR',
        fecha_pago=pago,
        fecha_arribo=arribo,
        num_operacion='123456' if pagada else '',
        linea_captura='LC123' if pagada else '',
        es_rectificacion=rectificacion,
    )


class Iso6346Tests(TestCase):

    def test_contenedor_valido_conocido(self):
        self.assertTrue(validar_iso6346('CSQU3054383'))

    def test_acepta_separadores(self):
        self.assertTrue(validar_iso6346(' csqu 305438-3 '))
        self.assertEqual(normalizar_contenedor('csqu 305438-3'), 'CSQU3054383')

    def test_rechaza_digito_incorrecto(self):
        self.assertFalse(validar_iso6346('CSQU3054384'))

    def test_rechaza_categoria_distinta_de_u_j_z(self):
        base = 'ABCD123456'
        self.assertFalse(validar_iso6346(base + str(digito_verificador(base))))

    def test_rechaza_basura(self):
        for valor in ('', None, 'INVALID', 'MSKU12345', 12345):
            self.assertFalse(validar_iso6346(valor))

    def test_normalizar_bl(self):
        self.assertEqual(normalizar_bl('  medu-12 345  '), 'MEDU12345')

    def test_fecha_limite_cuenta_dia_de_inicio(self):
        self.assertEqual(calcular_fecha_limite(date(2026, 12, 1), 7), date(2026, 12, 7))
        self.assertEqual(calcular_fecha_limite(date(2026, 12, 1), 1), date(2026, 12, 1))

    def test_fecha_limite_sin_datos(self):
        self.assertIsNone(calcular_fecha_limite(None, 7))
        self.assertIsNone(calcular_fecha_limite(date(2026, 12, 1), 0))


class DetectarSinAvisoTests(TestCase):

    def setUp(self):
        self.msc = Naviera.objects.create(nombre='MSC', code='MSC', owner_codes='MSCU, MEDU', dias_libres_default=10)
        self.ref = crear_ref('LCRR0100/26')
        self.cont = contenedor_valido('MSCU', 123456)
        Contenedor.objects.create(referencia=self.ref, num_cont=self.cont, tipo='40HC')
        GuiaBL.objects.create(referencia=self.ref, numero_guia='HOUSE-1', tipo_guia='H')
        GuiaBL.objects.create(referencia=self.ref, numero_guia='medu 123-456', tipo_guia='M')

    def correr(self):
        return vacios_detectar_sin_aviso(hoy=HOY)

    def test_crea_con_naviera_bl_master_y_dias_de_catalogo(self):
        self.assertEqual(self.correr(), 1)
        pre = PreAltaVacio.objects.get(contenedor=self.cont)
        self.assertEqual(pre.estado, 'SIN_AVISO')
        self.assertEqual(pre.naviera, self.msc)
        self.assertEqual(pre.bl, 'MEDU123456')
        self.assertEqual(pre.dias_libres, 10)
        self.assertEqual(pre.fuente_dias_libres, 'NAVIERA_CATALOGO')
        self.assertEqual(pre.fuente_fecha_inicio, 'CASA_ARRIBO')
        self.assertEqual(pre.fecha_limite, date(2026, 12, 10))
        self.assertEqual(pre.contenedor_casa.num_cont, self.cont)
        self.assertFalse(pre.requiere_revision)
        self.assertEqual(pre.eventos.count(), 1)

    def test_es_idempotente(self):
        self.correr()
        self.assertEqual(self.correr(), 0)
        self.assertEqual(PreAltaVacio.objects.count(), 1)

    def test_ignora_rectificaciones(self):
        rect = crear_ref('R1LCRR0100/26', rectificacion=True)
        Contenedor.objects.create(referencia=rect, num_cont=contenedor_valido('MSCU', 999999), tipo='40HC')
        self.correr()
        self.assertFalse(PreAltaVacio.objects.filter(referencia=rect).exists())

    def test_ignora_referencias_sin_pago_real(self):
        sin_pago = crear_ref('LCRR0101/26', pagada=False)
        Contenedor.objects.create(referencia=sin_pago, num_cont=contenedor_valido('MSCU', 222222), tipo='20DC')
        self.correr()
        self.assertFalse(PreAltaVacio.objects.filter(referencia=sin_pago).exists())

    def test_ignora_fuera_de_ventana(self):
        vieja = crear_ref('LCRR0102/26', pago=date(2026, 10, 1))
        Contenedor.objects.create(referencia=vieja, num_cont=contenedor_valido('MSCU', 333333), tipo='20DC')
        self.correr()
        self.assertFalse(PreAltaVacio.objects.filter(referencia=vieja).exists())

    def test_contenedor_invalido_va_a_revision_no_se_descarta(self):
        Contenedor.objects.create(referencia=self.ref, num_cont='MSCU1234569', tipo='20DC')
        self.correr()
        pre = PreAltaVacio.objects.get(contenedor='MSCU1234569')
        self.assertEqual(pre.estado, 'REVISION_REQUERIDA')
        self.assertTrue(pre.requiere_revision)
        self.assertIn('ISO 6346', pre.motivos_revision[0])

    def test_sin_fecha_arribo_va_a_revision_sin_fecha_limite(self):
        ref = crear_ref('LCRR0103/26', arribo=None)
        cont = contenedor_valido('MSCU', 444444)
        Contenedor.objects.create(referencia=ref, num_cont=cont, tipo='20DC')
        self.correr()
        pre = PreAltaVacio.objects.get(contenedor=cont)
        self.assertEqual(pre.estado, 'REVISION_REQUERIDA')
        self.assertIsNone(pre.fecha_limite)

    def test_naviera_desconocida_usa_default_marcado(self):
        cont = contenedor_valido('TGHU', 555555)
        Contenedor.objects.create(referencia=self.ref, num_cont=cont, tipo='40HC')
        self.correr()
        pre = PreAltaVacio.objects.get(contenedor=cont)
        self.assertIsNone(pre.naviera)
        self.assertEqual(pre.fuente_dias_libres, 'DEFAULT')
        self.assertEqual(pre.dias_libres, 7)

    def test_no_duplica_contenedor_abierto_en_otra_referencia(self):
        self.correr()
        otra = crear_ref('LCRR0104/26')
        Contenedor.objects.create(referencia=otra, num_cont=self.cont, tipo='40HC')
        self.assertEqual(self.correr(), 0)
        self.assertEqual(PreAltaVacio.objects.filter(contenedor=self.cont).count(), 1)


class RestriccionUnicaTests(TestCase):

    def test_un_solo_ciclo_activo_por_contenedor(self):
        cont = contenedor_valido('MSCU', 111111)
        a = crear_ref('LCRR0200/26')
        b = crear_ref('LCRR0201/26')
        primera = PreAltaVacio.objects.create(referencia=a, contenedor=cont)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                PreAltaVacio.objects.create(referencia=b, contenedor=cont)
        PreAltaVacio.objects.filter(pk=primera.pk).update(estado='CANCELADA')
        PreAltaVacio.objects.create(referencia=b, contenedor=cont)
        self.assertEqual(PreAltaVacio.objects.filter(contenedor=cont).count(), 2)


@override_settings(MEDIA_ROOT=MEDIA_TMP)
class TransicionesTests(TestCase):

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA_TMP, ignore_errors=True)

    def setUp(self):
        self.grupo, _ = Group.objects.get_or_create(name='Vacios')
        self.operador = User.objects.create_user('operador', password='x')
        self.operador.groups.add(self.grupo)
        self.ajeno = User.objects.create_user('ajeno', password='x')
        self.naviera = Naviera.objects.create(nombre='MSC', code='MSC', owner_codes='MSCU', dias_libres_default=7)
        self.patio = Patio.objects.create(nombre='Patio Esperanza')
        self.ref = crear_ref('LCRR0300/26')
        self.pre = PreAltaVacio.objects.create(
            referencia=self.ref,
            contenedor=contenedor_valido('MSCU', 777777),
            naviera=self.naviera,
            patio=self.patio,
            bl='MEDU1',
            fecha_arribo=date(2026, 12, 1),
            dias_libres=7,
            fecha_limite=date(2026, 12, 7),
        )

    def eir(self):
        return SimpleUploadedFile('eir.pdf', b'%PDF-1.4 eir', content_type='application/pdf')

    def test_flujo_completo(self):
        transicionar(self.pre, 'LISTA', usuario=self.operador)
        transicionar(self.pre, 'PREALTA_CONFIRMADA', usuario=self.operador, folio=' F-123 ')
        self.assertEqual(self.pre.folio, 'F-123')
        transicionar(self.pre, 'TRASLADO_PROGRAMADO', usuario=self.operador)
        transicionar(self.pre, 'ENTREGADA', usuario=self.operador, eir=self.eir())
        transicionar(self.pre, 'CERRADA', usuario=self.operador)
        self.assertEqual(self.pre.estado, 'CERRADA')
        self.assertEqual(self.pre.eventos.count(), 5)

    def test_no_permite_saltos(self):
        with self.assertRaises(ValidationError):
            transicionar(self.pre, 'ENTREGADA', usuario=self.operador, eir=self.eir())
        self.pre.refresh_from_db()
        self.assertEqual(self.pre.estado, 'SIN_AVISO')
        self.assertFalse(self.pre.eir_archivo)

    def test_estado_desconocido(self):
        with self.assertRaises(ValidationError):
            transicionar(self.pre, 'INVENTADO', usuario=self.operador)

    def test_folio_vacio_no_confirma(self):
        transicionar(self.pre, 'LISTA', usuario=self.operador)
        with self.assertRaises(ValidationError):
            transicionar(self.pre, 'PREALTA_CONFIRMADA', usuario=self.operador, folio='   ')
        self.pre.refresh_from_db()
        self.assertEqual(self.pre.estado, 'LISTA')

    def test_entregada_requiere_eir(self):
        transicionar(self.pre, 'LISTA', usuario=self.operador)
        transicionar(self.pre, 'PREALTA_CONFIRMADA', usuario=self.operador, folio='F1')
        transicionar(self.pre, 'TRASLADO_PROGRAMADO', usuario=self.operador)
        with self.assertRaises(ValidationError):
            transicionar(self.pre, 'ENTREGADA', usuario=self.operador)

    def test_lista_requiere_datos_completos(self):
        self.pre.patio = None
        self.pre.save()
        self.assertIn('Patio de devolución', faltantes_para_lista(self.pre))
        with self.assertRaises(ValidationError):
            transicionar(self.pre, 'LISTA', usuario=self.operador)

    def test_cancelar_y_revision_requieren_motivo(self):
        with self.assertRaises(ValidationError):
            transicionar(self.pre, 'CANCELADA', usuario=self.operador)
        with self.assertRaises(ValidationError):
            transicionar(self.pre, 'REVISION_REQUERIDA', usuario=self.operador, detalles=' ')

    def test_revision_registra_motivo_y_aprobar_lo_limpia(self):
        transicionar(self.pre, 'REVISION_REQUERIDA', usuario=self.operador, detalles='B/L no coincide')
        self.assertTrue(self.pre.requiere_revision)
        self.assertEqual(self.pre.motivos_revision, ['B/L no coincide'])
        transicionar(self.pre, 'LISTA', usuario=self.operador, detalles='Revisado con naviera')
        self.assertFalse(self.pre.requiere_revision)
        self.assertEqual(self.pre.motivos_revision, [])

    def test_aprobar_revision_no_salta_iso_invalido(self):
        self.pre.contenedor = 'MSCU1234569'
        self.pre.estado = 'REVISION_REQUERIDA'
        self.pre.requiere_revision = True
        self.pre.save()
        with self.assertRaises(ValidationError):
            transicionar(self.pre, 'LISTA', usuario=self.operador)

    def test_usuario_fuera_del_grupo_no_puede(self):
        with self.assertRaises(PermissionDenied):
            transicionar(self.pre, 'LISTA', usuario=self.ajeno)

    def test_superusuario_puede(self):
        admin = User.objects.create_superuser('admin', password='x')
        transicionar(self.pre, 'LISTA', usuario=admin)
        self.assertEqual(self.pre.estado, 'LISTA')

    def test_actualizar_datos_recalcula_y_registra(self):
        actualizar_datos(self.pre, self.operador, dias_libres=10)
        self.assertEqual(self.pre.fecha_limite, date(2026, 12, 10))
        self.assertEqual(self.pre.fuente_dias_libres, 'MANUAL')
        self.assertTrue(PreAltaEvento.objects.filter(pre_alta=self.pre, detalles__contains='dias_libres').exists())

    def test_asignar_naviera_toma_dias_de_catalogo(self):
        pre = PreAltaVacio.objects.create(
            referencia=crear_ref('LCRR0301/26'),
            contenedor=contenedor_valido('TGHU', 123123),
            fecha_arribo=date(2026, 12, 1),
            dias_libres=7,
            fuente_dias_libres='DEFAULT',
            fecha_limite=date(2026, 12, 7),
        )
        hapag = Naviera.objects.create(nombre='Hapag', code='HLC', dias_libres_default=14)
        actualizar_datos(pre, self.operador, naviera=hapag)
        self.assertEqual(pre.dias_libres, 14)
        self.assertEqual(pre.fuente_dias_libres, 'NAVIERA_CATALOGO')
        self.assertEqual(pre.fecha_limite, date(2026, 12, 14))

    def test_no_edita_despues_de_confirmar(self):
        transicionar(self.pre, 'LISTA', usuario=self.operador)
        transicionar(self.pre, 'PREALTA_CONFIRMADA', usuario=self.operador, folio='F1')
        with self.assertRaises(ValidationError):
            actualizar_datos(self.pre, self.operador, bl='OTRO')


class VistasTests(TestCase):

    def setUp(self):
        grupo, _ = Group.objects.get_or_create(name='Vacios')
        self.operador = User.objects.create_user('operador', password='x')
        self.operador.groups.add(grupo)
        self.ajeno = User.objects.create_user('ajeno', password='x')
        self.pre = PreAltaVacio.objects.create(
            referencia=crear_ref('LCRR0400/26'),
            contenedor=contenedor_valido('MSCU', 888888),
        )
        self.url = reverse('vacios:vacio_detalle', args=[self.pre.pk])

    def test_tablero_y_detalle_cargan(self):
        self.client.force_login(self.ajeno)
        self.assertEqual(self.client.get(reverse('vacios:dashboard')).status_code, 200)
        self.assertEqual(self.client.get(self.url).status_code, 200)

    def test_usuario_fuera_del_grupo_no_modifica(self):
        self.client.force_login(self.ajeno)
        self.client.post(self.url, {'accion': 'cambiar_estado', 'nuevo_estado': 'CANCELADA', 'detalles': 'x'})
        self.pre.refresh_from_db()
        self.assertEqual(self.pre.estado, 'SIN_AVISO')

    def test_cambio_de_estado_invalido_desde_la_vista(self):
        self.client.force_login(self.operador)
        resp = self.client.post(self.url, {'accion': 'cambiar_estado', 'nuevo_estado': 'CERRADA'}, follow=True)
        self.pre.refresh_from_db()
        self.assertEqual(self.pre.estado, 'SIN_AVISO')
        self.assertContains(resp, 'No se permite pasar')

    def test_operador_completa_datos_desde_la_vista(self):
        naviera = Naviera.objects.create(nombre='MSC', code='MSC', dias_libres_default=7)
        patio = Patio.objects.create(nombre='Patio Esperanza')
        self.client.force_login(self.operador)
        self.client.post(self.url, {
            'accion': 'actualizar_datos', 'naviera': naviera.pk, 'patio': patio.pk,
            'bl': 'medu 1', 'dias_libres': '7', 'fecha_arribo': '2026-12-01',
        })
        self.pre.refresh_from_db()
        self.assertEqual(self.pre.bl, 'MEDU1')
        self.assertEqual(self.pre.fecha_limite, date(2026, 12, 7))
        self.client.post(self.url, {'accion': 'cambiar_estado', 'nuevo_estado': 'LISTA'})
        self.pre.refresh_from_db()
        self.assertEqual(self.pre.estado, 'LISTA')


class InboundWebhookTests(TestCase):

    def test_inbound_webhook_idempotencia(self):
        url = reverse('vacios:inbound_webhook')
        data = {
            'from': 'naviera@msc.com',
            'to': 'prealtas@loginco.com.mx',
            'subject': 'Aviso Prealta',
            'text': 'Contenedor MSCU1234560',
            'headers': 'Message-ID: <unique-msg-id-123@msc.com>'
        }
        response1 = self.client.post(url, data)
        self.assertEqual(response1.status_code, 200)
        self.assertEqual(CorreoEntrante.objects.count(), 1)

        # Reenviar el mismo Message-ID (idempotente)
        response2 = self.client.post(url, data)
        self.assertEqual(response2.status_code, 200)
        self.assertEqual(CorreoEntrante.objects.count(), 1)


class SchedulerTests(TestCase):
    """El scheduler debe poder arrancar: antes importaba jobs inexistentes y tumbaba el servidor."""

    def test_start_registra_jobs_sin_error(self):
        from reportes import scheduler

        falso = mock.MagicMock()
        with mock.patch.object(scheduler, 'BackgroundScheduler', return_value=falso), \
                mock.patch.object(scheduler, 'DjangoJobStore'), \
                mock.patch.object(sys, 'argv', ['gunicorn']), \
                mock.patch.dict(os.environ, {'ENABLE_SCHEDULER': 'true'}, clear=False):
            os.environ.pop('RUN_MAIN', None)
            scheduler.start()

        ids = [c.kwargs.get('id') for c in falso.add_job.call_args_list]
        self.assertIn('vacios_detectar_sin_aviso', ids)
        falso.start.assert_called_once()
