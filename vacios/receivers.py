import logging

from django.db import transaction
from django.dispatch import receiver

from glosa.signals import documento_procesado

logger = logging.getLogger(__name__)


@receiver(documento_procesado)
def al_procesar_documento_glosa(sender, documento, **kwargs):
    """
    Re-verifica las pre-altas de la referencia cuando Glosa termina, reemplaza
    o cambia el tipo de un documento. No filtra por tipo: un documento que dejó
    de ser BL también cambia el resultado. Si nada cambió, la huella evita
    trabajo y eventos repetidos. Nunca propaga errores hacia Glosa.
    """
    referencia_id = getattr(documento, 'referencia_id', None)
    if not referencia_id:
        return

    def _verificar():
        from referencias.models import Referencia
        from .services_verificacion_bl import verificar_bl_referencia
        try:
            referencia = Referencia.objects.get(pk=referencia_id)
            verificar_bl_referencia(referencia, fuente='glosa')
        except Exception:  # noqa: BLE001 - la verificación no debe romper Glosa
            logger.exception('Vacíos: error al verificar B/L tras documento de Glosa %s', documento.pk)

    transaction.on_commit(_verificar)
