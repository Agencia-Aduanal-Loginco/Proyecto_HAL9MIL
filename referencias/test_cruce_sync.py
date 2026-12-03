import json
from datetime import timedelta
from django.test import TestCase, Client
from django.urls import reverse
from django.utils import timezone
from django.test import override_settings

from referencias.models import (
    Referencia, Contenedor, Doda, DodaReferencia,
    AvisoCruce, AvisoCruceReferencia, AvisoCruceContenedor,
    ExpedienteExtraccion, EventoContenedor
)
from referencias.sync_views import _upsert_avisos_cruce, _recalcular_expedientes


class CruceSyncAndExpedienteTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.ref = Referencia.objects.create(
            num_refe='LCLF0001/26',
            patente='1627',
            prefijo='LCLF',
        )
        self.cont = Contenedor.objects.create(
            referencia=self.ref,
            num_cont='MSCU1234567',
            tipo='40HC',
        )

    def test_upsert_avisos_cruce_and_recalcular_expediente_completo(self):
        ahora = timezone.now()
        futuro = ahora + timedelta(days=2)
        payload = [{
            'id_cruce': 1001,
            'acuse_avc': 'AVC51040820220000001001',
            'patente': '1627',
            'fecha_emision': ahora.isoformat(),
            'fecha_vigencia': futuro.isoformat(),
            'tag': 'TAG123',
            'gafete': 'GAF999',
            'placa': 'PLACA1',
            'referencias': [
                {'cons_id': 1, 'num_refe': 'LCLF0001/26', 'num_pedimento': '6001234', 'rfc_importador': 'ABC010101XYZ'}
            ],
            'contenedores': [
                {'cons_cont': 1, 'num_cont': 'MSCU1234567', 'candado': 'SELLO99'}
            ]
        }]
        stats = {'creadas': 0, 'actualizadas': 0, 'errores': 0}
        error_msgs = []
        _upsert_avisos_cruce(payload, stats, error_msgs)

        aviso = AvisoCruce.objects.get(id_cruce=1001)
        self.assertEqual(aviso.acuse_avc, 'AVC51040820220000001001')
        self.assertEqual(AvisoCruceReferencia.objects.filter(aviso=aviso).count(), 1)
        self.assertEqual(AvisoCruceContenedor.objects.filter(aviso=aviso).count(), 1)

        doda = Doda.objects.create(
            id_doda=5001,
            num_doda='DODA-KASU-01',
            patente='1627',
            cve_caat='3B74',
            fecha_doda=ahora,
        )
        DodaReferencia.objects.create(
            doda=doda,
            referencia=self.ref,
            num_refe='LCLF0001/26',
            cons_id=1,
        )

        _recalcular_expedientes()

        exp = ExpedienteExtraccion.objects.get(clave='LCLF0001/26:MSCU1234567')
        self.assertEqual(exp.estado_documental, 'COMPLETO')
        self.assertTrue(exp.es_kasu)
        self.assertEqual(exp.rfc_importador, 'ABC010101XYZ')
        self.assertIsNotNone(exp.doda)
        self.assertIsNotNone(exp.aviso_contenedor)

    def test_expediente_falta_avc_y_falta_doda(self):
        ahora = timezone.now()
        doda = Doda.objects.create(
            id_doda=5002,
            num_doda='DODA-KASU-02',
            patente='1627',
            cve_caat='3B74',
            fecha_doda=ahora,
        )
        DodaReferencia.objects.create(
            doda=doda,
            referencia=self.ref,
            num_refe='LCLF0001/26',
            cons_id=1,
        )
        _recalcular_expedientes()
        exp = ExpedienteExtraccion.objects.get(clave='LCLF0001/26:MSCU1234567')
        self.assertEqual(exp.estado_documental, 'FALTA_AVC')

    def test_expediente_avc_vencido(self):
        ahora = timezone.now()
        pasado = ahora - timedelta(days=2)
        payload = [{
            'id_cruce': 1002,
            'acuse_avc': 'AVC-VENCIDO',
            'patente': '1627',
            'fecha_emision': (ahora - timedelta(days=5)).isoformat(),
            'fecha_vigencia': pasado.isoformat(),
            'placa': 'PLVENC',
            'referencias': [{'cons_id': 1, 'num_refe': 'LCLF0001/26'}],
            'contenedores': [{'cons_cont': 1, 'num_cont': 'MSCU1234567', 'candado': 'CANDV'}],
        }]
        _upsert_avisos_cruce(payload, {'creadas': 0, 'actualizadas': 0, 'errores': 0}, [])
        _recalcular_expedientes()
        exp = ExpedienteExtraccion.objects.get(clave='LCLF0001/26:MSCU1234567')
        self.assertEqual(exp.estado_documental, 'AVC_VENCIDO')


@override_settings(SYNC_SECRET_KEY='test-secret-token')
class EventosContenedorApiTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.ref = Referencia.objects.create(num_refe='LCLF0002/26', patente='1627', prefijo='LCLF')
        self.cont = Contenedor.objects.create(referencia=self.ref, num_cont='MSCU7654321', tipo='20DC')
        self.exp = ExpedienteExtraccion.objects.create(
            clave='LCLF0002/26:MSCU7654321',
            referencia=self.ref,
            contenedor=self.cont,
            estado_documental='FALTA_AVC',
        )
        self.token = 'test-secret-token'

    def test_eventos_api_token_invalido(self):
        url = reverse('api_eventos_contenedor')
        resp = self.client.post(
            url,
            data=json.dumps({}),
            content_type='application/json',
            HTTP_AUTHORIZATION='Token wrong'
        )
        self.assertEqual(resp.status_code, 401)

    def test_eventos_api_expediente_no_encontrado(self):
        url = reverse('api_eventos_contenedor')
        payload = {
            'evento_id': 'evt:001',
            'clave_expediente': 'NOEXISTE:CONT',
            'tipo': 'extraccion.asignada',
            'ocurrido_en': '2026-11-25T10:00:00Z',
            'datos': {}
        }
        resp = self.client.post(
            url,
            data=json.dumps(payload),
            content_type='application/json',
            HTTP_AUTHORIZATION=f'Token {self.token}'
        )
        self.assertEqual(resp.status_code, 404)

    def test_eventos_api_crear_y_idempotencia(self):
        url = reverse('api_eventos_contenedor')
        payload = {
            'evento_id': 'evt:002',
            'clave_expediente': 'LCLF0002/26:MSCU7654321',
            'tipo': 'extraccion.asignada',
            'ocurrido_en': '2026-11-25T10:00:00Z',
            'datos': {'unidad': 'ECO 21'}
        }
        # Primer envío -> creado (200)
        resp1 = self.client.post(
            url,
            data=json.dumps(payload),
            content_type='application/json',
            HTTP_AUTHORIZATION=f'Token {self.token}'
        )
        self.assertEqual(resp1.status_code, 200)
        data1 = resp1.json()
        self.assertEqual(data1.get('status'), 'ok')
        self.assertNotIn('duplicado', data1)

        self.assertEqual(EventoContenedor.objects.filter(evento_id='evt:002').count(), 1)

        # Segundo envío con mismo evento_id -> duplicado idéntico (200)
        resp2 = self.client.post(
            url,
            data=json.dumps(payload),
            content_type='application/json',
            HTTP_AUTHORIZATION=f'Token {self.token}'
        )
        self.assertEqual(resp2.status_code, 200)
        data2 = resp2.json()
        self.assertTrue(data2.get('duplicado'))
        self.assertEqual(EventoContenedor.objects.filter(evento_id='evt:002').count(), 1)


def _local(y, m, d, h=0, mi=0, s=0):
    """Fecha aware en la zona del proyecto (America/Mexico_City)."""
    import datetime as _dt
    return timezone.make_aware(_dt.datetime(y, m, d, h, mi, s))


class VigenciaAvisoCruceTests(TestCase):
    """FEC_VIGAVC llega de CASA sin hora: el AVC vale todo ese día local."""

    def _aviso(self, vigencia):
        return AvisoCruce(id_cruce=1, acuse_avc='AVC1', patente='1627', fecha_vigencia=vigencia)

    def test_fin_vigencia_medianoche_es_final_del_dia(self):
        fin = self._aviso(_local(2026, 12, 8)).fin_vigencia()
        local = timezone.localtime(fin)
        self.assertEqual((local.date().isoformat(), local.hour, local.minute), ('2026-12-08', 23, 59))

    def test_fin_vigencia_con_hora_se_respeta(self):
        vig = _local(2026, 12, 8, 14, 30)
        self.assertEqual(self._aviso(vig).fin_vigencia(), vig)

    def test_sin_fecha(self):
        aviso = self._aviso(None)
        self.assertIsNone(aviso.fin_vigencia())
        self.assertEqual(aviso.estado_vigencia(), 'SIN_FECHA')
        self.assertTrue(aviso.esta_vigente())

    def test_estados(self):
        aviso = self._aviso(_local(2026, 12, 8))
        self.assertEqual(aviso.estado_vigencia(_local(2026, 12, 7, 10)), 'VIGENTE')
        self.assertEqual(aviso.estado_vigencia(_local(2026, 12, 8, 0, 0, 1)), 'VENCE_HOY')
        self.assertEqual(aviso.estado_vigencia(_local(2026, 12, 8, 23, 59)), 'VENCE_HOY')
        self.assertEqual(aviso.estado_vigencia(_local(2026, 12, 9, 0, 0, 1)), 'VENCIDO')
        self.assertFalse(aviso.esta_vigente(_local(2026, 12, 9, 0, 0, 1)))

    def test_expediente_completo_el_ultimo_dia_de_vigencia(self):
        """Antes se marcaba AVC_VENCIDO desde las 00:00 del último día."""
        ref = Referencia.objects.create(num_refe='LCLF0009/26', patente='1627', prefijo='LCLF')
        Contenedor.objects.create(referencia=ref, num_cont='MSCU0000009', tipo='40HC')
        hoy = timezone.localtime().date()
        payload = [{
            'id_cruce': 2001,
            'acuse_avc': 'AVC-HOY',
            'patente': '1627',
            'fecha_emision': (timezone.now() - timedelta(days=7)).isoformat(),
            # Como lo manda el agente: sin zona y a medianoche.
            'fecha_vigencia': f'{hoy.isoformat()}T00:00:00',
            'referencias': [{'cons_id': 1, 'num_refe': 'LCLF0009/26'}],
            'contenedores': [{'cons_cont': 1, 'num_cont': 'MSCU0000009', 'candado': 'C1'}],
        }]
        _upsert_avisos_cruce(payload, {'creadas': 0, 'actualizadas': 0, 'errores': 0}, [])
        _recalcular_expedientes()
        exp = ExpedienteExtraccion.objects.get(clave='LCLF0009/26:MSCU0000009')
        self.assertNotEqual(exp.estado_documental, 'AVC_VENCIDO')
        self.assertIsNotNone(exp.aviso_contenedor)


class DetalleAvisoCruceTests(TestCase):
    def setUp(self):
        from django.contrib.auth.models import User
        self.client = Client()
        self.client.force_login(User.objects.create_user('detalle_avc', password='x'))
        self.ref = Referencia.objects.create(num_refe='LCLF0010/26', patente='1627', prefijo='LCLF')
        Contenedor.objects.create(referencia=self.ref, num_cont='MSCU0000010', tipo='40HC')
        Contenedor.objects.create(referencia=self.ref, num_cont='MSCU0000011', tipo='40HC')
        self.url = reverse('detalle', kwargs={'num_refe': self.ref.num_refe})

    def _aviso(self, id_cruce, vigencia, conts, emision=None):
        aviso = AvisoCruce.objects.create(
            id_cruce=id_cruce, acuse_avc=f'AVC{id_cruce}', patente='1627',
            fecha_emision=emision or timezone.now() - timedelta(days=1),
            fecha_vigencia=vigencia,
        )
        AvisoCruceReferencia.objects.create(aviso=aviso, cons_id=1, num_refe=self.ref.num_refe)
        for i, c in enumerate(conts, start=1):
            AvisoCruceContenedor.objects.create(aviso=aviso, cons_cont=i, num_cont=c, candado=f'SELLO{i}')
        return aviso

    def test_sin_avc_ni_doda_no_muestra_seccion(self):
        html = self.client.get(self.url).content.decode()
        self.assertNotIn('id="avisos-cruce"', html)
        self.assertNotIn('data-avc-estado', html)

    def test_avc_vigente(self):
        self._aviso(1, timezone.now() + timedelta(days=3), ['MSCU0000010', 'MSCU0000011'])
        html = self.client.get(self.url).content.decode()
        self.assertIn('data-avc-estado="VIGENTE"', html)
        self.assertIn('AVC vigente hasta', html)
        self.assertNotIn('sin AVC vigente', html)

    def test_avc_vencido_marca_encabezado_y_contenedores(self):
        self._aviso(1, timezone.now() - timedelta(days=2), ['MSCU0000010', 'MSCU0000011'])
        html = self.client.get(self.url).content.decode()
        self.assertIn('data-avc-estado="VENCIDO"', html)
        self.assertIn('AVC vencido', html)
        self.assertIn('sin AVC vigente', html)
        self.assertIn('MSCU0000010, MSCU0000011', html)

    def test_encabezado_toma_el_avc_vigente_aunque_haya_uno_vencido(self):
        self._aviso(1, timezone.now() - timedelta(days=5), ['MSCU0000010'],
                    emision=timezone.now() - timedelta(days=12))
        self._aviso(2, timezone.now() + timedelta(days=4), ['MSCU0000010'])
        html = self.client.get(self.url).content.decode()
        self.assertIn('data-avc-estado="VIGENTE"', html)
        # MSCU0000011 no aparece en ningún AVC vigente.
        self.assertIn('sin AVC vigente', html)
        self.assertIn('MSCU0000011', html)

    def test_contenedor_con_espacios_en_casa_cuenta_como_cubierto(self):
        Contenedor.objects.filter(num_cont='MSCU0000011').update(num_cont='MSCU 000001-1')
        self._aviso(1, timezone.now() + timedelta(days=3), ['MSCU0000010', 'MSCU0000011'])
        html = self.client.get(self.url).content.decode()
        self.assertNotIn('sin AVC vigente', html)

    def test_avc_cancelado_no_cuenta_como_vigente(self):
        aviso = self._aviso(1, timezone.now() + timedelta(days=3), ['MSCU0000010', 'MSCU0000011'])
        aviso.fecha_baja = timezone.now()
        aviso.save()
        html = self.client.get(self.url).content.decode()
        self.assertIn('data-avc-estado="CANCELADO"', html)
        self.assertIn('AVC cancelado', html)
        self.assertNotIn('AVC sin fecha de vigencia', html)
        self.assertIn('sin AVC vigente', html)
        self.assertIn('>Cancelado<', html)

    def test_cancelado_y_vigente_manda_el_vigente(self):
        cancelado = self._aviso(2, timezone.now() + timedelta(days=3), ['MSCU0000010', 'MSCU0000011'])
        cancelado.fecha_baja = timezone.now()
        cancelado.save()
        self._aviso(1, timezone.now() + timedelta(days=5), ['MSCU0000010', 'MSCU0000011'],
                    emision=timezone.now() - timedelta(days=3))
        html = self.client.get(self.url).content.decode()
        self.assertIn('data-avc-estado="VIGENTE"', html)
        self.assertNotIn('sin AVC vigente', html)

    def test_muestra_todos_los_candados(self):
        aviso = self._aviso(1, timezone.now() + timedelta(days=3), ['MSCU0000010'])
        aviso.contenedores_listados.update(candados=['S1', 'S2', 'S3'])
        html = self.client.get(self.url).content.decode()
        self.assertIn('MSCU0000010 · S1, S2, S3', html)

    def test_payload_con_candados_nulo_no_truena(self):
        payload = [{
            'id_cruce': 3001, 'acuse_avc': 'AVC3001', 'patente': '1627',
            'referencias': [{'cons_id': 1, 'num_refe': self.ref.num_refe}],
            'contenedores': [{'cons_cont': 1, 'num_cont': 'MSCU0000010', 'candado': 'X', 'candados': None}],
        }]
        stats = {'creadas': 0, 'actualizadas': 0, 'errores': 0}
        _upsert_avisos_cruce(payload, stats, [])
        self.assertEqual(stats['errores'], 0)
        self.assertEqual(AvisoCruceContenedor.objects.get(aviso__id_cruce=3001).candados, [])

    def test_avc_vence_hoy(self):
        hoy = timezone.localtime().date()
        self._aviso(1, _local(hoy.year, hoy.month, hoy.day), ['MSCU0000010', 'MSCU0000011'])
        html = self.client.get(self.url).content.decode()
        self.assertIn('data-avc-estado="VENCE_HOY"', html)

    def test_doda_dado_de_baja(self):
        doda = Doda.objects.create(id_doda=1, num_doda='138719425', patente='1627',
                                   fecha_doda=timezone.now(), fecha_baja=timezone.now(),
                                   baj_doda='138719425')
        DodaReferencia.objects.create(doda=doda, num_refe=self.ref.num_refe, cons_id=1)
        html = self.client.get(self.url).content.decode()
        self.assertIn('id="avisos-cruce"', html)
        self.assertIn('Dado de baja', html)
        self.assertIn('Sin aviso de cruce registrado', html)


class CancelacionYCandadosAvisoCruceTests(TestCase):
    def test_avc_vigente_que_llega_con_fecha_baja_queda_falta_avc(self):
        ref = Referencia.objects.create(num_refe='LCLF0020/26', patente='1627', prefijo='LCLF')
        Contenedor.objects.create(referencia=ref, num_cont='MSCU0000020', tipo='40HC')
        doda = Doda.objects.create(id_doda=10, num_doda='DODA-20', patente='1627', fecha_doda=timezone.now())
        DodaReferencia.objects.create(doda=doda, num_refe=ref.num_refe, cons_id=1)

        payload = [{
            'id_cruce': 3001,
            'acuse_avc': 'AVC-CANCEL',
            'patente': '1627',
            'fecha_emision': timezone.now().isoformat(),
            'fecha_vigencia': (timezone.now() + timedelta(days=5)).isoformat(),
            'referencias': [{'cons_id': 1, 'num_refe': 'LCLF0020/26'}],
            'contenedores': [{'cons_cont': 1, 'num_cont': 'MSCU0000020', 'candado': 'C1'}],
        }]
        _upsert_avisos_cruce(payload, {'creadas': 0, 'actualizadas': 0, 'errores': 0}, [])
        _recalcular_expedientes()
        exp = ExpedienteExtraccion.objects.get(clave='LCLF0020/26:MSCU0000020')
        self.assertEqual(exp.estado_documental, 'COMPLETO')

        # Ahora llega con fecha_baja (cancelado)
        payload[0]['fecha_baja'] = timezone.now().isoformat()
        _upsert_avisos_cruce(payload, {'creadas': 0, 'actualizadas': 0, 'errores': 0}, [])
        _recalcular_expedientes()
        exp.refresh_from_db()
        self.assertEqual(exp.estado_documental, 'FALTA_AVC')

    def test_dos_avc_mas_reciente_cancelado_usa_otro(self):
        ref = Referencia.objects.create(num_refe='LCLF0021/26', patente='1627', prefijo='LCLF')
        Contenedor.objects.create(referencia=ref, num_cont='MSCU0000021', tipo='40HC')
        doda = Doda.objects.create(id_doda=11, num_doda='DODA-21', patente='1627', fecha_doda=timezone.now())
        DodaReferencia.objects.create(doda=doda, num_refe=ref.num_refe, cons_id=1)

        aviso1_payload = {
            'id_cruce': 3002,
            'acuse_avc': 'AVC-VIEJO',
            'patente': '1627',
            'fecha_emision': (timezone.now() - timedelta(days=2)).isoformat(),
            'fecha_vigencia': (timezone.now() + timedelta(days=5)).isoformat(),
            'referencias': [{'cons_id': 1, 'num_refe': 'LCLF0021/26'}],
            'contenedores': [{'cons_cont': 1, 'num_cont': 'MSCU0000021', 'candado': 'C1'}],
        }
        aviso2_payload = {
            'id_cruce': 3003,
            'acuse_avc': 'AVC-NUEVO-CANCEL',
            'patente': '1627',
            'fecha_emision': timezone.now().isoformat(),
            'fecha_vigencia': (timezone.now() + timedelta(days=5)).isoformat(),
            'fecha_baja': timezone.now().isoformat(),
            'referencias': [{'cons_id': 1, 'num_refe': 'LCLF0021/26'}],
            'contenedores': [{'cons_cont': 1, 'num_cont': 'MSCU0000021', 'candado': 'C2'}],
        }
        _upsert_avisos_cruce([aviso1_payload, aviso2_payload], {'creadas': 0, 'actualizadas': 0, 'errores': 0}, [])
        _recalcular_expedientes()
        exp = ExpedienteExtraccion.objects.get(clave='LCLF0021/26:MSCU0000021')
        self.assertEqual(exp.estado_documental, 'COMPLETO')
        self.assertEqual(exp.aviso_contenedor.aviso.acuse_avc, 'AVC-VIEJO')

    def test_candados_multiples_y_fallback_payload_viejo(self):
        ref = Referencia.objects.create(num_refe='LCLF0022/26', patente='1627', prefijo='LCLF')
        Contenedor.objects.create(referencia=ref, num_cont='MSCU0000022', tipo='40HC')

        payload_nuevo = [{
            'id_cruce': 3004,
            'acuse_avc': 'AVC-CANDADOS',
            'patente': '1627',
            'fecha_emision': timezone.now().isoformat(),
            'fecha_vigencia': (timezone.now() + timedelta(days=5)).isoformat(),
            'referencias': [{'cons_id': 1, 'num_refe': 'LCLF0022/26'}],
            'contenedores': [{'cons_cont': 1, 'num_cont': 'MSCU0000022', 'candado': 'C1', 'candados': ['C1', 'C2', 'C3']}],
        }]
        _upsert_avisos_cruce(payload_nuevo, {'creadas': 0, 'actualizadas': 0, 'errores': 0}, [])
        ac_cont = AvisoCruceContenedor.objects.get(aviso__id_cruce=3004)
        self.assertEqual(ac_cont.candado, 'C1')
        self.assertEqual(ac_cont.candados, ['C1', 'C2', 'C3'])

        payload_viejo = [{
            'id_cruce': 3005,
            'acuse_avc': 'AVC-VIEJO-SIN-CANDADOS',
            'patente': '1627',
            'fecha_emision': timezone.now().isoformat(),
            'fecha_vigencia': (timezone.now() + timedelta(days=5)).isoformat(),
            'referencias': [{'cons_id': 1, 'num_refe': 'LCLF0022/26'}],
            'contenedores': [{'cons_cont': 1, 'num_cont': 'MSCU0000022', 'candado': 'C1'}],
        }]
        _upsert_avisos_cruce(payload_viejo, {'creadas': 0, 'actualizadas': 0, 'errores': 0}, [])
        ac_cont_old = AvisoCruceContenedor.objects.get(aviso__id_cruce=3005)
        self.assertEqual(ac_cont_old.candados, [])
