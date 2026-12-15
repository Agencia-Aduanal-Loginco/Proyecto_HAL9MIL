from django.dispatch import receiver
from glosa.signals import documento_procesado
from .services_verificacion_bl import verificar_bl_referencia


@receiver(documento_procesado)
def al_procesar_documento_glosa(sender, documento, **kwargs):
    if documento.tipo_documento == 'BL':
        verificar_bl_referencia(documento.referencia)
