from django.test import TestCase, override_settings
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from glosa.models import DocumentoReferencia
from glosa.signals import documento_procesado
from glosa.services_procesamiento import procesar_documento
from referencias.models import Referencia

@override_settings(IA_HABILITADA=False, ANTHROPIC_API_KEY='')
class GlosaSignalsTest(TestCase):
    def test_documento_procesado_signal_emitted(self):
        ref = Referencia.objects.create(num_refe="SIGTEST/26", patente="1656")
        user = User.objects.create_user(username='siguser', password='pw')
        doc = DocumentoReferencia.objects.create(
            referencia=ref, tipo_documento='BL', activo=True,
            archivo=SimpleUploadedFile("bl.pdf", b'%PDF-1.4 BL TEST', content_type="application/pdf")
        )

        signals_received = []

        def receiver(sender, **kwargs):
            signals_received.append(kwargs.get('documento'))

        documento_procesado.connect(receiver)
        try:
            procesar_documento(doc.pk, usuario_id=user.pk, clasificar=False)
            self.assertEqual(len(signals_received), 1)
            self.assertEqual(signals_received[0].pk, doc.pk)
        finally:
            documento_procesado.disconnect(receiver)
