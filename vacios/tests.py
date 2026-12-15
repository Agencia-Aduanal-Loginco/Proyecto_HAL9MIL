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
from glosa.models import DocumentoReferencia
from glosa.signals import documento_procesado

from .estados import actualizar_datos, faltantes_para_lista, transicionar
from .iso6346 import (
    calcular_fecha_limite,
    digito_verificador,
    normalizar_bl,
    normalizar_contenedor,
    validar_iso6346,
)
from .jobs import vacios_detectar_sin_aviso
from .models import CorreoEntrante, Naviera, Notificacion, Patio, PreAltaEvento, PreAltaVacio
from .services_verificacion_bl import verificar_bl, verificar_bl_referencia, verificar_bl_reglas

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
        # Evento de creación + evento de la verificación inicial contra el B/L.
        self.assertEqual(pre.eventos.filter(estado_anterior='').count(), 1)
        self.assertNotEqual(pre.verificacion_bl_estado, 'PENDIENTE')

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
        cont = contenedor_valido('MSCU', 777777)
        Contenedor.objects.create(referencia=self.ref, num_cont=cont, tipo='40HC')
        GuiaBL.objects.create(referencia=self.ref, numero_guia='MEDU1', tipo_guia='M')
        DocumentoReferencia.objects.create(
            referencia=self.ref,
            tipo_documento='BL',
            activo=True,
            procesamiento_estado='LISTO',
            datos_extraidos={
                'numero_bl': 'MEDU1',
                'naviera': 'MSC',
                'contenedores': [{'numero': cont, 'sello': 'S1', 'tipo': '40HC', 'bultos': 10, 'peso_bruto_kg': 1000}],
            }
        )
        self.pre = PreAltaVacio.objects.create(
            referencia=self.ref,
            contenedor=cont,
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
        self.assertGreaterEqual(self.pre.eventos.count(), 5)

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


INBOUND = {'VACIOS_INBOUND_USER': 'sendgrid', 'VACIOS_INBOUND_PASS': 'secreto'}


def basic_auth(usuario, clave):
    import base64
    return 'Basic ' + base64.b64encode(f'{usuario}:{clave}'.encode()).decode()


@override_settings(MEDIA_ROOT=MEDIA_TMP)
class InboundWebhookTests(TestCase):

    def setUp(self):
        self.url = reverse('vacios:inbound_webhook')
        self.data = {
            'from': 'naviera@msc.com',
            'to': 'prealtas@loginco.com.mx',
            'subject': 'Aviso Prealta',
            'text': 'Contenedor MSCU1234560',
            'headers': 'Message-ID: <unique-msg-id-123@msc.com>',
        }

    @override_settings(**INBOUND)
    def test_idempotente_por_message_id(self):
        auth = basic_auth('sendgrid', 'secreto')
        self.assertEqual(self.client.post(self.url, self.data, HTTP_AUTHORIZATION=auth).status_code, 200)
        self.assertEqual(self.client.post(self.url, self.data, HTTP_AUTHORIZATION=auth).status_code, 200)
        self.assertEqual(CorreoEntrante.objects.count(), 1)
        self.assertFalse(CorreoEntrante.objects.get().procesado)

    @override_settings(**INBOUND)
    def test_rechaza_sin_credenciales_o_incorrectas(self):
        self.assertEqual(self.client.post(self.url, self.data).status_code, 401)
        resp = self.client.post(self.url, self.data, HTTP_AUTHORIZATION=basic_auth('sendgrid', 'otra'))
        self.assertEqual(resp.status_code, 401)
        self.assertEqual(CorreoEntrante.objects.count(), 0)

    @override_settings(VACIOS_INBOUND_USER='', VACIOS_INBOUND_PASS='')
    def test_sin_configurar_responde_503(self):
        resp = self.client.post(self.url, self.data, HTTP_AUTHORIZATION=basic_auth('', ''))
        self.assertEqual(resp.status_code, 503)
        self.assertEqual(CorreoEntrante.objects.count(), 0)

    @override_settings(**INBOUND)
    def test_guarda_adjuntos_sin_repetir(self):
        from .models import DocumentoVacio
        data = dict(self.data,
                    attachment1=SimpleUploadedFile('a.pdf', b'%PDF-1 mismo'),
                    attachment2=SimpleUploadedFile('b.pdf', b'%PDF-1 mismo'))
        self.client.post(self.url, data, HTTP_AUTHORIZATION=basic_auth('sendgrid', 'secreto'))
        self.assertEqual(DocumentoVacio.objects.count(), 1)
        self.assertEqual(DocumentoVacio.objects.get().estado_procesamiento, 'PENDIENTE')


def prealta_lista(num_refe, contenedor, fecha_limite=date(2026, 12, 7)):
    return PreAltaVacio.objects.create(
        referencia=crear_ref(num_refe),
        contenedor=contenedor,
        naviera=Naviera.objects.get_or_create(nombre='MSC', code='MSC')[0],
        patio=Patio.objects.get_or_create(nombre='Patio Esperanza')[0],
        bl='MEDU1',
        fecha_arribo=date(2026, 12, 1),
        dias_libres=7,
        fecha_limite=fecha_limite,
        estado='PREALTA_ENVIADA',
    )


class GatewayTests(TestCase):

    def setUp(self):
        from .services_gateway import vacios_reconciliar_gateway
        self.reconciliar = vacios_reconciliar_gateway
        self.pre = prealta_lista('LCRR0500/26', contenedor_valido('MSCU', 500500))

    def respuesta(self, status, json_data=None, text=''):
        r = mock.MagicMock(status_code=status, text=text)
        r.json.return_value = json_data or {}
        return r

    @override_settings(LOGINCO_API_URL='', LOGINCO_API_KEY='')
    def test_sin_api_no_inventa_folio(self):
        with mock.patch('vacios.services_gateway.requests.post') as post:
            self.assertEqual(self.reconciliar(), 0)
        post.assert_not_called()
        self.pre.refresh_from_db()
        self.assertEqual(self.pre.estado, 'PREALTA_ENVIADA')
        self.assertEqual(self.pre.folio, '')

    @override_settings(LOGINCO_API_URL='https://api.test', LOGINCO_API_KEY='k')
    def test_folio_recibido_confirma_con_bitacora_e_idempotency_key(self):
        with mock.patch('vacios.services_gateway.requests.post',
                        return_value=self.respuesta(201, {'folio': 'LGC-9'})) as post:
            self.assertEqual(self.reconciliar(), 1)
        self.assertTrue(post.call_args.kwargs['headers']['Idempotency-Key'])
        self.pre.refresh_from_db()
        self.assertEqual((self.pre.estado, self.pre.folio), ('PREALTA_CONFIRMADA', 'LGC-9'))
        self.assertTrue(self.pre.eventos.filter(fuente='job_reconciliar', estado_nuevo='PREALTA_CONFIRMADA').exists())

    @override_settings(LOGINCO_API_URL='https://api.test', LOGINCO_API_KEY='k')
    def test_respuesta_sin_folio_no_confirma(self):
        with mock.patch('vacios.services_gateway.requests.post', return_value=self.respuesta(200, {})):
            self.assertEqual(self.reconciliar(), 0)
        self.pre.refresh_from_db()
        self.assertEqual(self.pre.estado, 'PREALTA_ENVIADA')

    @override_settings(LOGINCO_API_URL='https://api.test', LOGINCO_API_KEY='k')
    def test_rechazo_4xx_manda_a_revision(self):
        with mock.patch('vacios.services_gateway.requests.post',
                        return_value=self.respuesta(422, text='B/L no existe')):
            self.reconciliar()
        self.pre.refresh_from_db()
        self.assertEqual(self.pre.estado, 'REVISION_REQUERIDA')
        self.assertIn('B/L no existe', self.pre.motivos_revision[0])

    @override_settings(LOGINCO_API_URL='https://api.test', LOGINCO_API_KEY='k')
    def test_error_5xx_se_reintenta_despues(self):
        with mock.patch('vacios.services_gateway.requests.post', return_value=self.respuesta(503)):
            self.reconciliar()
        self.pre.refresh_from_db()
        self.assertEqual(self.pre.estado, 'PREALTA_ENVIADA')


@override_settings(TWILIO_ACCOUNT_SID='AC1', TWILIO_CONTENT_SID_VACIO_VENCE='HX1',
                   VACIOS_WHATSAPP_COORDINADORES='+5215511111111,+5215522222222')
class AlertasTests(TestCase):

    def setUp(self):
        from .jobs import vacios_alertas_vencimiento
        self.alertas = vacios_alertas_vencimiento
        self.mañana = prealta_lista('LCRR0600/26', contenedor_valido('MSCU', 600600), fecha_limite=date(2026, 12, 12))
        self.lejana = prealta_lista('LCRR0601/26', contenedor_valido('MSCU', 600601), fecha_limite=date(2026, 12, 20))

    def test_envia_solo_lo_que_toca_y_no_duplica(self):
        with mock.patch('whatsapp.client.send_template', return_value={'sid': 'SM1'}) as enviar:
            self.assertEqual(self.alertas(hoy=HOY), 2)
            self.assertEqual(self.alertas(hoy=HOY), 0)
        self.assertEqual(enviar.call_count, 2)
        variables = enviar.call_args.args[2]
        self.assertEqual(variables['1'], self.mañana.contenedor)
        self.assertEqual(variables['3'], '12/12/2026')
        self.assertFalse(Notificacion.objects.filter(pre_alta=self.lejana).exists())

    def test_fallo_de_twilio_queda_error_y_se_reintenta(self):
        with mock.patch('whatsapp.client.send_template', return_value={}):
            self.assertEqual(self.alertas(hoy=HOY), 0)
        self.assertEqual(set(Notificacion.objects.values_list('estado', flat=True)), {'ERROR'})
        with mock.patch('whatsapp.client.send_template', return_value={'sid': 'SM2'}):
            self.assertEqual(self.alertas(hoy=HOY), 2)
        self.assertEqual(set(Notificacion.objects.values_list('estado', flat=True)), {'ENVIADO'})

    @override_settings(TWILIO_CONTENT_SID_VACIO_VENCE='')
    def test_sin_plantilla_queda_pendiente_y_no_se_marca_enviado(self):
        with mock.patch('whatsapp.client.send_template') as enviar:
            self.alertas(hoy=HOY)
        enviar.assert_not_called()
        self.assertEqual(set(Notificacion.objects.values_list('estado', flat=True)), {'PENDIENTE'})

    @override_settings(VACIOS_WHATSAPP_COORDINADORES='')
    def test_sin_destinatarios_no_crea_nada(self):
        self.assertEqual(self.alertas(hoy=HOY), 0)
        self.assertFalse(Notificacion.objects.exists())

    def test_vencido_y_dia_cero(self):
        hoy = PreAltaVacio.objects.create(referencia=crear_ref('LCRR0602/26'), contenedor=contenedor_valido('MSCU', 600602),
                                          fecha_limite=HOY)
        with mock.patch('whatsapp.client.send_template', return_value={'sid': 'SM3'}):
            self.alertas(hoy=HOY)
        self.assertEqual(set(Notificacion.objects.filter(pre_alta=hoy).values_list('tipo', flat=True)), {'T_0'})
        self.assertEqual(set(Notificacion.objects.filter(pre_alta=self.mañana).values_list('tipo', flat=True)), {'T_1'})


class ResumenDiarioTests(TestCase):

    @override_settings(VACIOS_EMAILS_RESUMEN='trafico@loginco.com.mx',
                       EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
    def test_envia_correo_una_vez_por_dia(self):
        from django.core import mail
        from .jobs import vacios_resumen_diario
        prealta_lista('LCRR0700/26', contenedor_valido('MSCU', 700700), fecha_limite=HOY)
        conteos = vacios_resumen_diario(hoy=HOY)
        vacios_resumen_diario(hoy=HOY)
        self.assertEqual(conteos['activos'], 1)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('Vencen hoy o mañana', mail.outbox[0].body)
        self.assertEqual(Notificacion.objects.get().estado, 'ENVIADO')


class MetricasTests(TestCase):

    def test_sin_datos_no_inventa_porcentajes(self):
        from .metricas import calcular_metricas_vacios
        m = calcular_metricas_vacios(hoy=HOY)
        self.assertEqual(m['total'], 0)
        self.assertIsNone(m['cumplimiento_dias_libres_pct'])
        self.assertIsNone(m['automaticas_pct'])

    def test_calcula_con_datos_reales(self):
        from .metricas import calcular_metricas_vacios
        ref = crear_ref('LCRR0800/26')
        Contenedor.objects.create(referencia=ref, num_cont=contenedor_valido('MSCU', 800800), tipo='40HC')
        vacios_detectar_sin_aviso(hoy=HOY)
        PreAltaVacio.objects.create(referencia=crear_ref('LCRR0801/26'), contenedor=contenedor_valido('MSCU', 800801),
                                    fecha_limite=date(2026, 12, 1))
        m = calcular_metricas_vacios(hoy=HOY)
        self.assertEqual(m['total'], 2)
        self.assertEqual(m['automaticas_pct'], 50.0)
        self.assertEqual(m['vencidas_activas'], 2)

    def test_pagina_de_metricas_carga(self):
        u = User.objects.create_user('u', password='x')
        self.client.force_login(u)
        resp = self.client.get(reverse('vacios:metricas'))
        self.assertContains(resp, 'Sin datos')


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
        self.assertIn('vacios_reporte_semanal', ids)
        self.assertIn('vacios_reporte_mensual', ids)
        falso.start.assert_called_once()


def marcar_entregada(pre, cuando):
    """Pasa la pre-alta a ENTREGADA con evento fechado en `cuando` (datetime aware)."""
    pre.estado = 'ENTREGADA'
    pre.save(update_fields=['estado'])
    ev = PreAltaEvento.objects.create(pre_alta=pre, estado_anterior='TRASLADO_PROGRAMADO',
                                      estado_nuevo='ENTREGADA', fuente='usuario')
    PreAltaEvento.objects.filter(pk=ev.pk).update(creado_en=cuando)
    return pre


def a_las_12(dia):
    from datetime import datetime, time
    from django.utils import timezone as tz
    return tz.make_aware(datetime.combine(dia, time(12, 0)))


class PestanasTableroTests(TestCase):

    def setUp(self):
        self.user = User.objects.create_user('consulta', password='x')
        self.client.force_login(self.user)
        self.pendiente = prealta_lista('LCRR0900/26', contenedor_valido('MSCU', 900900))
        self.entregada = marcar_entregada(
            prealta_lista('LCRR0901/26', contenedor_valido('MSCU', 900901)), a_las_12(date(2026, 12, 6)))
        self.cancelada = PreAltaVacio.objects.create(
            referencia=crear_ref('LCRR0902/26'), contenedor=contenedor_valido('MSCU', 900902), estado='CANCELADA')
        self.lista = prealta_lista('LCRR0903/26', contenedor_valido('MSCU', 900903))
        self.lista.estado = 'LISTA'
        self.lista.save(update_fields=['estado'])

    def _ids(self, tab):
        resp = self.client.get(reverse('vacios:dashboard'), {'tab': tab})
        self.assertEqual(resp.status_code, 200)
        return {p.pk for p in resp.context['prealtas']}, resp

    def test_prealta_solo_estado_lista(self):
        ids, _ = self._ids('prealta')
        self.assertEqual(ids, {self.lista.pk})

    def test_entregadas_con_fecha_de_entrega(self):
        ids, resp = self._ids('entregadas')
        self.assertEqual(ids, {self.entregada.pk})
        self.assertEqual(resp.context['prealtas'][0].fecha_entrega.date(), date(2026, 12, 6))

    def test_historial_incluye_todo(self):
        ids, resp = self._ids('historial')
        self.assertEqual(ids, {self.pendiente.pk, self.entregada.pk, self.cancelada.pk, self.lista.pk})
        self.assertEqual(dict((c, t) for c, _, t in resp.context['pestanas']),
                         {'prealta': 1, 'entregadas': 1, 'historial': 4})

    def test_tab_invalida_y_estado_fuera_de_pestana(self):
        resp = self.client.get(reverse('vacios:dashboard'), {'tab': 'otra', 'estado': 'CANCELADA'})
        self.assertEqual(resp.context['tab'], 'prealta')
        self.assertEqual({p.pk for p in resp.context['prealtas']}, {self.lista.pk})


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend', VACIOS_EMAILS_RESUMEN='')
class ReportesVaciosTests(TestCase):

    def setUp(self):
        from reportes.models import Destinatario
        Destinatario.objects.create(nombre='Semanal', email='Semanal@loginco.com.mx', recibe_vacios_semanal=True)
        Destinatario.objects.create(nombre='Inactivo', email='off@loginco.com.mx', activo=False,
                                    recibe_vacios_semanal=True, recibe_vacios_diario=True)
        Destinatario.objects.create(nombre='Diario', email='diario@loginco.com.mx', recibe_vacios_diario=True)

    def test_destinatarios_por_periodo(self):
        from .notificaciones import correos_reporte
        self.assertEqual(correos_reporte('semanal'), ['semanal@loginco.com.mx'])
        self.assertEqual(correos_reporte('diario'), ['diario@loginco.com.mx'])
        self.assertEqual(correos_reporte('mensual'), [])

    @override_settings(VACIOS_EMAILS_RESUMEN='trafico@loginco.com.mx,Diario@loginco.com.mx')
    def test_diario_suma_variable_de_entorno_sin_duplicar(self):
        from .notificaciones import correos_reporte
        self.assertEqual(correos_reporte('diario'), ['diario@loginco.com.mx', 'trafico@loginco.com.mx'])

    def test_periodos(self):
        from .jobs import periodo_reporte
        lunes = date(2026, 12, 14)
        self.assertEqual(periodo_reporte('semanal', lunes), (date(2026, 12, 7), date(2026, 12, 13)))
        self.assertEqual(periodo_reporte('mensual', date(2027, 1, 1)), (date(2026, 12, 1), date(2026, 12, 31)))

    def test_reporte_semanal_entregados_y_dedupe(self):
        from django.core import mail
        from .jobs import vacios_reporte_periodo
        lunes = date(2026, 12, 14)
        marcar_entregada(prealta_lista('LCRR0910/26', contenedor_valido('MSCU', 910910),
                                       fecha_limite=date(2026, 12, 10)), a_las_12(date(2026, 12, 9)))
        marcar_entregada(prealta_lista('LCRR0911/26', contenedor_valido('MSCU', 910911),
                                       fecha_limite=date(2026, 12, 8)), a_las_12(date(2026, 12, 11)))
        marcar_entregada(prealta_lista('LCRR0912/26', contenedor_valido('MSCU', 910912)),
                         a_las_12(date(2026, 12, 2)))  # semana anterior: no cuenta
        prealta_lista('LCRR0913/26', contenedor_valido('MSCU', 910913), fecha_limite=date(2026, 12, 12))

        conteos = vacios_reporte_periodo('semanal', hoy=lunes)
        vacios_reporte_periodo('semanal', hoy=lunes)

        self.assertEqual(conteos['entregados'], 2)
        self.assertEqual(conteos['a_tiempo'], 1)
        self.assertEqual(conteos['fuera_de_tiempo'], 1)
        self.assertEqual(conteos['pendientes'], 1)
        self.assertEqual(conteos['pendientes_vencidos'], 1)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['semanal@loginco.com.mx'])
        self.assertIn('Reporte semanal de vacíos 07/12/2026 al 13/12/2026', mail.outbox[0].subject)
        self.assertIn('FUERA 3 día(s)', mail.outbox[0].body)

    def test_resumen_diario_incluye_entregados_ayer(self):
        from django.core import mail
        from .jobs import vacios_resumen_diario
        marcar_entregada(prealta_lista('LCRR0920/26', contenedor_valido('MSCU', 920920),
                                       fecha_limite=date(2026, 12, 12)), a_las_12(date(2026, 12, 10)))
        conteos = vacios_resumen_diario(hoy=HOY)
        self.assertEqual(conteos['entregados_ayer'], 1)
        self.assertIn('Entregados ayer (10/12/2026): 1', mail.outbox[0].body)


@override_settings(VACIOS_VERIFICACION_BL_MODO='ACTIVO')
class VerificacionBlTests(TestCase):

    def setUp(self):
        self.maersk = Naviera.objects.create(
            nombre='MAERSK LINE', code='MSK', owner_codes='', alias='MAERSK, MAERSK LINE, MAERSK A/S'
        )
        self.ref = crear_ref('LCRR1000/26')
        self.cont = contenedor_valido('MSCU', 654321)
        Contenedor.objects.create(referencia=self.ref, num_cont=self.cont, tipo='40HC')
        GuiaBL.objects.create(referencia=self.ref, numero_guia='KA0032115', tipo_guia='M')
        self.pre = PreAltaVacio.objects.create(
            referencia=self.ref,
            contenedor=self.cont,
            naviera=self.maersk,
            bl='KA0032115',
            estado='SIN_AVISO',
        )

    def test_01_sin_bl(self):
        verificar_bl(self.pre)
        self.assertEqual(self.pre.verificacion_bl_estado, 'SIN_BL')
        self.assertEqual(self.pre.estado, 'REVISION_REQUERIDA')
        self.assertTrue(any('[BL-B1]' in m for m in self.pre.motivos_revision))

    def test_02_se_sube_bl_y_cuadra(self):
        verificar_bl(self.pre)
        self.assertEqual(self.pre.estado, 'REVISION_REQUERIDA')

        doc = DocumentoReferencia.objects.create(
            referencia=self.ref,
            tipo_documento='BL',
            activo=True,
            procesamiento_estado='LISTO',
            datos_extraidos={
                'numero_bl': 'KA0032115',
                'naviera': 'MAERSK A/S',
                'contenedores': [{'numero': self.cont, 'sello': 'S1', 'tipo': "40'HC", 'bultos': 10, 'peso_bruto_kg': 1000}],
            }
        )
        verificar_bl(self.pre)
        self.assertEqual(self.pre.verificacion_bl_estado, 'OK')
        self.assertEqual(self.pre.estado, 'SIN_AVISO')

    def test_03_contenedor_difiere_un_digito(self):
        cont_mal = contenedor_valido('MSCU', 654322)
        DocumentoReferencia.objects.create(
            referencia=self.ref, tipo_documento='BL', activo=True, procesamiento_estado='LISTO',
            datos_extraidos={
                'numero_bl': 'KA0032115',
                'naviera': 'MAERSK A/S',
                'contenedores': [{'numero': cont_mal, 'sello': 'S1', 'tipo': '40HC', 'bultos': 10, 'peso_bruto_kg': 1000}],
            }
        )
        verificar_bl(self.pre)
        self.assertEqual(self.pre.verificacion_bl_estado, 'DISCREPANCIA')
        self.assertTrue(any('[BL-B5]' in r['mensaje'] for r in self.pre.verificacion_bl['reglas']))

    def test_04_bl_sin_prefijo_scac_vs_casa(self):
        GuiaBL.objects.filter(referencia=self.ref).update(numero_guia='MAEU279663873')
        self.pre.bl = '279663873'
        self.pre.save()
        DocumentoReferencia.objects.create(
            referencia=self.ref, tipo_documento='BL', activo=True, procesamiento_estado='LISTO',
            datos_extraidos={
                'numero_bl': '279663873',
                'naviera': 'MAERSK',
                'contenedores': [{'numero': self.cont, 'sello': 'S1', 'tipo': '40HC', 'bultos': 10, 'peso_bruto_kg': 1000}],
            }
        )
        verificar_bl(self.pre)
        self.assertEqual(self.pre.verificacion_bl_estado, 'OK')

    def test_05_bl_otra_referencia(self):
        DocumentoReferencia.objects.create(
            referencia=self.ref, tipo_documento='BL', activo=True, procesamiento_estado='LISTO',
            datos_extraidos={
                'numero_bl': 'OTROBL999',
                'naviera': 'MAERSK',
                'contenedores': [{'numero': self.cont, 'sello': 'S1', 'tipo': '40HC', 'bultos': 10, 'peso_bruto_kg': 1000}],
            }
        )
        verificar_bl(self.pre)
        self.assertEqual(self.pre.verificacion_bl_estado, 'DISCREPANCIA')
        self.assertTrue(any('[BL-B3]' in r['mensaje'] for r in self.pre.verificacion_bl['reglas']))

    def test_06_naviera_alias_y_falla(self):
        doc = DocumentoReferencia.objects.create(
            referencia=self.ref, tipo_documento='BL', activo=True, procesamiento_estado='LISTO',
            datos_extraidos={
                'numero_bl': 'KA0032115',
                'naviera': 'MAERSK A/S',
                'contenedores': [{'numero': self.cont, 'sello': 'S1', 'tipo': '40HC', 'bultos': 10, 'peso_bruto_kg': 1000}],
            }
        )
        verificar_bl(self.pre)
        self.assertEqual(self.pre.verificacion_bl_estado, 'OK')

        doc.datos_extraidos['naviera'] = 'MSC'
        doc.save()
        verificar_bl(self.pre, fuente='manual')
        self.assertEqual(self.pre.verificacion_bl_estado, 'DISCREPANCIA')
        self.assertTrue(any('[BL-B7]' in r['mensaje'] for r in self.pre.verificacion_bl['reglas']))

    def test_07_contenedor_leasing_uetu(self):
        cont_uetu = contenedor_valido('UETU', 670061)
        Contenedor.objects.filter(referencia=self.ref).update(num_cont=cont_uetu)
        self.pre.contenedor = cont_uetu
        self.pre.patio_id = Patio.objects.create(nombre='Patio P').id
        self.pre.fecha_limite = date(2026, 12, 15)
        self.pre.save()

        DocumentoReferencia.objects.create(
            referencia=self.ref, tipo_documento='BL', activo=True, procesamiento_estado='LISTO',
            datos_extraidos={
                'numero_bl': 'KA0032115',
                'naviera': 'MAERSK',
                'contenedores': [{'numero': cont_uetu, 'sello': 'S1', 'tipo': '40HC', 'bultos': 10, 'peso_bruto_kg': 1000}],
            }
        )
        verificar_bl(self.pre)
        self.assertEqual(self.pre.verificacion_bl_estado, 'OK')
        transicionar(self.pre, 'LISTA', usuario=getattr(self, 'operador', None))
        self.assertEqual(self.pre.estado, 'LISTA')

    def test_08_bl_en_proceso(self):
        doc = DocumentoReferencia.objects.create(
            referencia=self.ref, tipo_documento='BL', activo=True, procesamiento_estado='PROCESANDO',
            datos_extraidos={}
        )
        verificar_bl(self.pre)
        self.assertEqual(self.pre.verificacion_bl_estado, 'BL_EN_PROCESO')
        self.assertEqual(self.pre.estado, 'SIN_AVISO')

        doc.procesamiento_estado = 'LISTO'
        doc.datos_extraidos = {
            'numero_bl': 'KA0032115',
            'naviera': 'MAERSK',
            'contenedores': [{'numero': self.cont, 'sello': 'S1', 'tipo': '40HC', 'bultos': 10, 'peso_bruto_kg': 1000}],
        }
        doc.save()
        with self.captureOnCommitCallbacks(execute=True):
            documento_procesado.send(sender=DocumentoReferencia, documento=doc)
        self.pre.refresh_from_db()
        self.assertEqual(self.pre.verificacion_bl_estado, 'OK')

    def test_09_bl_en_error(self):
        DocumentoReferencia.objects.create(
            referencia=self.ref, tipo_documento='BL', activo=True, procesamiento_estado='ERROR',
            datos_extraidos={}
        )
        verificar_bl(self.pre)
        self.assertEqual(self.pre.verificacion_bl_estado, 'DISCREPANCIA')
        self.assertTrue(any('[BL-B2]' in r['mensaje'] for r in self.pre.verificacion_bl['reglas']))

    def test_10_dos_bl_activos_incompatibles(self):
        DocumentoReferencia.objects.create(
            referencia=self.ref, tipo_documento='BL', activo=True, procesamiento_estado='LISTO',
            datos_extraidos={'numero_bl': 'BL-ONE', 'contenedores': [{'numero': self.cont, 'tipo': '40HC', 'bultos': 1, 'peso_bruto_kg': 100}]}
        )
        DocumentoReferencia.objects.create(
            referencia=self.ref, tipo_documento='BL', activo=True, procesamiento_estado='LISTO',
            datos_extraidos={'numero_bl': 'BL-TWO', 'contenedores': [{'numero': self.cont, 'tipo': '40HC', 'bultos': 1, 'peso_bruto_kg': 100}]}
        )
        verificar_bl(self.pre)
        self.assertEqual(self.pre.verificacion_bl_estado, 'DISCREPANCIA')
        self.assertTrue(any('[BL-B9]' in r['mensaje'] for r in self.pre.verificacion_bl['reglas']))

    def test_11_prealta_confirmada_con_diferencia(self):
        self.pre.estado = 'PREALTA_CONFIRMADA'
        self.pre.folio = 'FOLIO123'
        self.pre.save()

        with override_settings(VACIOS_WHATSAPP_COORDINADORES='525512345678'):
            verificar_bl(self.pre)
            self.assertEqual(self.pre.estado, 'REVISION_REQUERIDA')
            self.assertEqual(Notificacion.objects.filter(tipo='BL_DISCREPANCIA').count(), 1)

    def test_12_revision_motivo_manual_mas_bl_b1(self):
        self.pre.estado = 'REVISION_REQUERIDA'
        self.pre.requiere_revision = True
        self.pre.motivos_revision = ['Motivo manual', '[BL-B1] La referencia no tiene B/L en Glosa.']
        self.pre.save()

        DocumentoReferencia.objects.create(
            referencia=self.ref, tipo_documento='BL', activo=True, procesamiento_estado='LISTO',
            datos_extraidos={
                'numero_bl': 'KA0032115', 'naviera': 'MAERSK',
                'contenedores': [{'numero': self.cont, 'sello': 'S1', 'tipo': '40HC', 'bultos': 10, 'peso_bruto_kg': 1000}],
            }
        )
        verificar_bl(self.pre)
        self.assertEqual(self.pre.estado, 'REVISION_REQUERIDA')

    def test_13_aprobacion_manual_con_discrepancia(self):
        self.pre.patio = Patio.objects.create(nombre='Patio 13')
        self.pre.fecha_limite = date(2026, 12, 30)
        self.pre.save()
        grupo, _ = Group.objects.get_or_create(name='Vacios')
        operador = User.objects.create_user('operador13', password='x')
        operador.groups.add(grupo)
        doc = DocumentoReferencia.objects.create(
            referencia=self.ref, tipo_documento='BL', activo=True, procesamiento_estado='LISTO',
            datos_extraidos={
                'numero_bl': 'DIFERENTE01', 'naviera': 'MAERSK',
                'contenedores': [{'numero': self.cont, 'sello': 'S1', 'tipo': '40HC', 'bultos': 10, 'peso_bruto_kg': 1000}],
            }
        )
        verificar_bl(self.pre)
        self.assertEqual(self.pre.estado, 'REVISION_REQUERIDA')

        # La persona aprueba la diferencia y puede pasarla a LISTA.
        transicionar(self.pre, 'LISTA', usuario=operador, detalles='Error de la naviera en el B/L; CASA correcto')
        self.assertEqual(self.pre.estado, 'LISTA')
        self.assertEqual(self.pre.verificacion_bl['aprobado_por'], 'operador13')

        # Volver a verificar con los mismos datos no la regresa a revisión.
        verificar_bl(self.pre, forzar=True)
        self.assertEqual(self.pre.estado, 'LISTA')

        # Si cambian los datos, la aprobación ya no vale.
        doc.datos_extraidos['numero_bl'] = 'DIFERENTE02'
        doc.save()
        verificar_bl(self.pre)
        self.assertEqual(self.pre.estado, 'REVISION_REQUERIDA')

    def test_14_huella_igual_no_crea_eventos(self):
        DocumentoReferencia.objects.create(
            referencia=self.ref, tipo_documento='BL', activo=True, procesamiento_estado='LISTO',
            datos_extraidos={
                'numero_bl': 'KA0032115', 'naviera': 'MAERSK',
                'contenedores': [{'numero': self.cont, 'sello': 'S1', 'tipo': '40HC', 'bultos': 10, 'peso_bruto_kg': 1000}],
            }
        )
        verificar_bl(self.pre)
        eventos_count = self.pre.eventos.count()
        verificar_bl(self.pre)
        self.assertEqual(self.pre.eventos.count(), eventos_count)

    @override_settings(VACIOS_VERIFICACION_BL_MODO='SOMBRA')
    def test_15_modo_sombra(self):
        verificar_bl(self.pre)
        self.assertEqual(self.pre.verificacion_bl_estado, 'SIN_BL')
        self.assertEqual(self.pre.estado, 'SIN_AVISO')

    def test_16_error_verificacion_no_rompe_glosa(self):
        from glosa.services_procesamiento import procesar_documento
        doc = DocumentoReferencia.objects.create(
            referencia=self.ref, tipo_documento='BL', activo=True, procesamiento_estado='LISTO',
            datos_extraidos={}
        )
        with mock.patch('vacios.services_verificacion_bl.verificar_bl_reglas', side_effect=RuntimeError('falla')), \
             mock.patch('glosa.services_procesamiento._extraer'), \
             mock.patch('glosa.services_procesamiento.recalcular_glosa'), \
             self.captureOnCommitCallbacks(execute=True):
            procesar_documento(doc.pk, clasificar=False)
        doc.refresh_from_db()
        self.assertEqual(doc.procesamiento_estado, 'LISTO')

    def test_17_revision_por_bl_b3_se_libera_y_regresa_lista(self):
        self.pre.patio = Patio.objects.create(nombre='Patio L')
        self.pre.fecha_limite = date(2026, 12, 10)
        self.pre.save()
        grupo, _ = Group.objects.get_or_create(name='Vacios')
        operador = User.objects.create_user('operador17', password='x')
        operador.groups.add(grupo)

        doc = DocumentoReferencia.objects.create(
            referencia=self.ref, tipo_documento='BL', activo=True, procesamiento_estado='LISTO',
            datos_extraidos={'numero_bl': 'KA0032115', 'naviera': 'MAERSK', 'contenedores': [{'numero': self.cont, 'tipo': '40HC', 'bultos': 10, 'peso_bruto_kg': 1000}]}
        )
        verificar_bl(self.pre)
        self.assertEqual(self.pre.verificacion_bl_estado, 'OK')
        transicionar(self.pre, 'LISTA', usuario=operador)
        self.assertEqual(self.pre.estado, 'LISTA')

        doc.datos_extraidos['numero_bl'] = 'MAL'
        doc.save()
        verificar_bl(self.pre)
        self.assertEqual(self.pre.estado, 'REVISION_REQUERIDA')

        doc.datos_extraidos['numero_bl'] = 'KA0032115'
        doc.save()
        verificar_bl(self.pre)
        self.assertEqual(self.pre.verificacion_bl_estado, 'OK')
        self.assertEqual(self.pre.estado, 'LISTA')

    def test_18_revision_por_bl_b5_no_se_libera_sola(self):
        doc = DocumentoReferencia.objects.create(
            referencia=self.ref, tipo_documento='BL', activo=True, procesamiento_estado='LISTO',
            datos_extraidos={
                'numero_bl': 'KA0032115', 'naviera': 'MAERSK',
                'contenedores': [{'numero': contenedor_valido('MSCU', 999999), 'tipo': '40HC', 'bultos': 10, 'peso_bruto_kg': 1000}],
            }
        )
        verificar_bl(self.pre)
        self.assertEqual(self.pre.estado, 'REVISION_REQUERIDA')
        self.assertTrue(any('[BL-B5]' in m for m in self.pre.motivos_revision))

        doc.datos_extraidos['contenedores'] = [{'numero': self.cont, 'tipo': '40HC', 'bultos': 10, 'peso_bruto_kg': 1000}]
        doc.save()
        verificar_bl(self.pre)
        self.assertEqual(self.pre.estado, 'REVISION_REQUERIDA')

    def test_19_referencia_consolidada_b12_falla(self):
        GuiaBL.objects.create(referencia=self.ref, numero_guia='HOUSE123', tipo_guia='H')
        DocumentoReferencia.objects.create(
            referencia=self.ref, tipo_documento='BL', activo=True, procesamiento_estado='LISTO',
            datos_extraidos={
                'numero_bl': 'KA0032115', 'naviera': 'MAERSK',
                'contenedores': [{'numero': self.cont, 'tipo': '40HC', 'bultos': 10, 'peso_bruto_kg': 1000}],
            }
        )
        verificar_bl(self.pre)
        self.assertEqual(self.pre.verificacion_bl_estado, 'DISCREPANCIA')
        self.assertTrue(any('[BL-B12]' in r['mensaje'] for r in self.pre.verificacion_bl['reglas']))

    def test_20_b3_compara_solo_contra_guia_m(self):
        GuiaBL.objects.filter(referencia=self.ref).update(tipo_guia='H', numero_guia='KA0032115')
        DocumentoReferencia.objects.create(
            referencia=self.ref, tipo_documento='BL', activo=True, procesamiento_estado='LISTO',
            datos_extraidos={
                'numero_bl': 'KA0032115', 'naviera': 'MAERSK',
                'contenedores': [{'numero': self.cont, 'tipo': '40HC', 'bultos': 10, 'peso_bruto_kg': 1000}],
            }
        )
        verificar_bl(self.pre)
        self.assertEqual(self.pre.verificacion_bl_estado, 'DISCREPANCIA')
        self.assertTrue(any('[BL-B3]' in r['mensaje'] for r in self.pre.verificacion_bl['reglas']))


@override_settings(VACIOS_VERIFICACION_BL_MODO='ACTIVO')
class VerificacionBlCorreccionesTests(TestCase):
    """Casos de la revisión del 2026-12-14 (motivos unidos, liberación, aprobación, job)."""
    def setUp(self):
        self.nav = Naviera.objects.create(nombre='MAERSK LINE', code='MSK', alias='MAERSK')
        self.ref = crear_ref('LCRR2000/26')
        self.cont = contenedor_valido('MSCU', 123123)
        Contenedor.objects.create(referencia=self.ref, num_cont=self.cont, tipo='40HC')
        GuiaBL.objects.create(referencia=self.ref, numero_guia='KA0032115', tipo_guia='M')
        self.pre = PreAltaVacio.objects.create(referencia=self.ref, contenedor=self.cont, naviera=self.nav,
                                               bl='KA0032115', estado='SIN_AVISO')
        g, _ = Group.objects.get_or_create(name='Vacios')
        self.op = User.objects.create_user('op_corr', password='x'); self.op.groups.add(g)

    def doc(self, num='KA0032115', conts=None):
        conts = conts if conts is not None else [self.cont]
        return DocumentoReferencia.objects.create(referencia=self.ref, tipo_documento='BL', activo=True,
            procesamiento_estado='LISTO', datos_extraidos={'numero_bl': num, 'naviera': 'MAERSK',
            'contenedores': [{'numero': c, 'tipo': '40HC', 'bultos': 1, 'peso_bruto_kg': 1} for c in conts]})

    def test_a_motivo_unido_no_debe_liberar_si_hubo_contenedor(self):
        otro = contenedor_valido('MSCU', 999999)
        d = self.doc(num='OTRO123456', conts=[otro])   # falla B3 y B5
        verificar_bl(self.pre)
        self.assertEqual(self.pre.estado, 'REVISION_REQUERIDA')
        d.datos_extraidos = {'numero_bl': 'KA0032115', 'naviera': 'MAERSK',
                             'contenedores': [{'numero': self.cont, 'tipo': '40HC', 'bultos': 1, 'peso_bruto_kg': 1}]}
        d.save()
        verificar_bl(self.pre)
        self.assertEqual(self.pre.estado, 'REVISION_REQUERIDA', 'se libero sola con motivo de contenedor')

    def test_b_liberar_a_lista_sin_patio_no_debe_explotar(self):
        self.pre.patio = Patio.objects.create(nombre='P'); self.pre.fecha_limite = date(2026, 12, 30); self.pre.save()
        d = self.doc()
        verificar_bl(self.pre)
        transicionar(self.pre, 'LISTA', usuario=self.op)
        d.datos_extraidos['numero_bl'] = 'MAL999999'; d.save()
        verificar_bl(self.pre)
        self.assertEqual(self.pre.estado, 'REVISION_REQUERIDA')
        PreAltaVacio.objects.filter(pk=self.pre.pk).update(patio=None)
        self.pre.refresh_from_db()
        d.datos_extraidos['numero_bl'] = 'KA0032115'; d.save()
        verificar_bl(self.pre)  # no debe lanzar
        self.assertIn(self.pre.estado, ('SIN_AVISO',))

    def test_e_b9_tres_bl(self):
        self.doc('KA0032115'); self.doc('ZZ0000001'); self.doc('KA0032115')
        reglas = verificar_bl_reglas(self.pre, list(DocumentoReferencia.objects.filter(referencia=self.ref)))
        b9 = [r for r in reglas if r['codigo'] == 'B9'][0]
        self.assertEqual(b9['estado'], 'FALLA')

    def test_f_cambio_tipo_de_bl_a_otro_reverifica(self):
        d = self.doc(); verificar_bl(self.pre)
        self.assertEqual(self.pre.verificacion_bl_estado, 'OK')
        d.tipo_documento = 'FACTURA'; d.save()
        from glosa.signals import documento_procesado
        with self.captureOnCommitCallbacks(execute=True):
            documento_procesado.send(sender=DocumentoReferencia, documento=d)
        self.pre.refresh_from_db()
        self.assertEqual(self.pre.verificacion_bl_estado, 'SIN_BL')

    def test_g_aprobacion_se_pierde_si_cambian_datos(self):
        self.pre.patio = Patio.objects.create(nombre='P'); self.pre.fecha_limite = date(2026, 12, 30); self.pre.save()
        d = self.doc(num='OTRO123456')
        verificar_bl(self.pre)
        transicionar(self.pre, 'SIN_AVISO', usuario=self.op, detalles='aprobado')
        self.assertEqual(self.pre.estado, 'SIN_AVISO')
        d.datos_extraidos['numero_bl'] = 'OTRO777777'; d.save()
        verificar_bl(self.pre)
        self.assertEqual(self.pre.estado, 'REVISION_REQUERIDA')

    @override_settings(VACIOS_VERIFICACION_BL_DESDE='2099-01-01')
    def test_h_desde_no_mueve_historico(self):
        verificar_bl(self.pre)
        self.assertEqual(self.pre.verificacion_bl_estado, 'SIN_BL')
        self.assertEqual(self.pre.estado, 'SIN_AVISO')

    def test_i_job_horario(self):
        from vacios.jobs import vacios_verificar_bl
        self.assertEqual(vacios_verificar_bl(), 1)
        self.pre.refresh_from_db()
        self.assertEqual(self.pre.verificacion_bl_estado, 'SIN_BL')

    def test_j_tablero_y_detalle_muestran_verificacion(self):
        self.client.force_login(self.op)
        verificar_bl(self.pre)
        resp = self.client.get(reverse('vacios:dashboard'), {'tab': 'historial', 'verificacion_bl': 'SIN_BL'})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual([p.pk for p in resp.context['prealtas']], [self.pre.pk])
        self.assertContains(resp, 'B/L Glosa')
        resp = self.client.get(reverse('vacios:dashboard'), {'tab': 'historial', 'verificacion_bl': 'OK'})
        self.assertEqual(list(resp.context['prealtas']), [])

        resp = self.client.get(reverse('vacios:vacio_detalle', args=[self.pre.pk]))
        self.assertContains(resp, 'Verificación contra B/L de Glosa')
        self.assertContains(resp, 'Subir el B/L en Glosa')
        self.assertContains(resp, '[BL-B1]')

        self.doc()
        resp = self.client.post(reverse('vacios:vacio_detalle', args=[self.pre.pk]), {'accion': 'reverificar_bl'}, follow=True)
        self.pre.refresh_from_db()
        self.assertEqual(self.pre.verificacion_bl_estado, 'OK')
        self.assertEqual(self.pre.estado, 'SIN_AVISO')
