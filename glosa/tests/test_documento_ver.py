import os
import shutil
import tempfile
from unittest.mock import PropertyMock, patch

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from glosa.models import DocumentoReferencia
from referencias.models import Referencia

MEDIA_TMP = tempfile.mkdtemp(prefix='glosa_ver_media_')


@patch.dict(os.environ, {'JEV_AI_API_KEY': '', 'TYPESAFE_API_KEY': ''})
@override_settings(IA_HABILITADA=False, ANTHROPIC_API_KEY='', MEDIA_ROOT=MEDIA_TMP)
class DocumentoVerTest(TestCase):

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA_TMP, ignore_errors=True)

    def setUp(self):
        self.user = User.objects.create_user(username='capturista', password='x')
        self.client = Client()
        self.client.force_login(self.user)
        self.ref = Referencia.objects.create(num_refe='LCRR7777/26', num_pedimento='7654321')
        self.doc = DocumentoReferencia.objects.create(
            referencia=self.ref,
            archivo=SimpleUploadedFile('019SZH2610079HBL-obl清晰.pdf', b'%PDF-1.4 bl', content_type='application/pdf'),
            tipo_documento='BL',
        )
        self.url = reverse('glosa:documento_ver', args=[self.doc.pk])

    def test_sirve_el_pdf_desde_disco(self):
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['Content-Type'], 'application/pdf')
        self.assertIn('inline', resp['Content-Disposition'])
        self.assertEqual(b''.join(resp.streaming_content), b'%PDF-1.4 bl')

    def test_archivo_faltante_regresa_al_expediente_con_aviso(self):
        self.doc.archivo.storage.delete(self.doc.archivo.name)
        resp = self.client.get(self.url, follow=True)
        self.assertRedirects(resp, reverse('glosa:glosa_ia_detalle', args=[self.ref.num_refe]))
        self.assertContains(resp, 'ya no está en el almacenamiento')

    def test_en_spaces_redirige_a_url_firmada(self):
        with patch('glosa.views._almacenamiento_remoto', return_value=True), \
                patch('django.db.models.fields.files.FieldFile.url', new_callable=PropertyMock,
                      return_value='https://spaces.example/firmada?X-Amz-Signature=abc'):
            resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp['Location'], 'https://spaces.example/firmada?X-Amz-Signature=abc')

    def test_requiere_sesion(self):
        self.client.logout()
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 302)
        self.assertIn('/login/', resp['Location'])

    def test_expediente_enlaza_a_la_vista_y_no_a_media(self):
        resp = self.client.get(reverse('glosa:glosa_ia_detalle', args=[self.ref.num_refe]))
        self.assertContains(resp, self.url)
        self.assertNotContains(resp, '/media/glosa_documentos/')
