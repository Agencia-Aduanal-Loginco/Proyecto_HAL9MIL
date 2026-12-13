"""
Servicios de pasarela (Gateway) para integración con Loginco API y navieras.
"""
import hashlib
import logging
import requests
from django.conf import settings
from django.utils import timezone
from .models import PreAltaVacio, PreAltaEvento

logger = logging.getLogger(__name__)


class LogincoApiGateway:
    """
    Gateway API Loginco con Idempotency-Key y manejo de errores 4xx/5xx.
    """
    def __init__(self):
        self.base_url = getattr(settings, 'LOGINCO_API_URL', 'https://api.loginco.com.mx/v1')
        self.api_key = getattr(settings, 'LOGINCO_API_KEY', '')

    def enviar_prealta(self, pre_alta) -> dict:
        url = f"{self.base_url}/vacios/prealtas"
        idempotency_key = hashlib.sha256(
            f"{pre_alta.id}-{pre_alta.contenedor}-{pre_alta.referencia.num_refe}".encode('utf-8')
        ).hexdigest()
        headers = {
            'Authorization': f'Bearer {self.api_key}',
            'Idempotency-Key': idempotency_key,
            'Content-Type': 'application/json',
        }
        payload = {
            'referencia': pre_alta.referencia.num_refe,
            'contenedor': pre_alta.contenedor,
            'naviera': pre_alta.naviera.code if pre_alta.naviera else '',
            'bl': pre_alta.bl,
            'patio': pre_alta.patio.nombre if pre_alta.patio else '',
            'fecha_limite': str(pre_alta.fecha_limite) if pre_alta.fecha_limite else '',
        }

        if not self.api_key:
            # Modo simulado / manual si no hay credenciales configuradas
            return {'exito': True, 'folio': f'SIMULADO-{pre_alta.pk}', 'status_code': 200}

        try:
            resp = requests.post(url, json=payload, headers=headers, timeout=30)
            if resp.status_code in (200, 201):
                data = resp.json()
                folio = data.get('folio', '')
                return {'exito': True, 'folio': folio, 'status_code': resp.status_code}
            elif 400 <= resp.status_code < 500:
                logger.error('Loginco API 4xx error: %s - %s', resp.status_code, resp.text)
                return {'exito': False, 'error': resp.text, 'status_code': resp.status_code}
            else:
                logger.warning('Loginco API 5xx error / retryable: %s - %s', resp.status_code, resp.text)
                return {'exito': False, 'error': resp.text, 'status_code': resp.status_code, 'reintentar': True}
        except Exception as e:
            logger.exception('Error de red al conectar con API Loginco: %s', e)
            return {'exito': False, 'error': str(e), 'reintentar': True}


def vacios_reconciliar_gateway():
    """
    Job de reconciliación para pre-altas en PREALTA_ENVIADA.
    """
    pendientes = PreAltaVacio.objects.filter(estado='PREALTA_ENVIADA')
    gateway = LogincoApiGateway()
    reconciliadas = 0
    for p in pendientes:
        res = gateway.enviar_prealta(p)
        if res.get('exito'):
            p.folio = res.get('folio', p.folio)
            p.estado = 'PREALTA_CONFIRMADA'
            p.save()
            PreAltaEvento.objects.create(
                pre_alta=p,
                estado_anterior='PREALTA_ENVIADA',
                estado_nuevo='PREALTA_CONFIRMADA',
                fuente='job_reconciliar',
                detalles='Reconciliado automáticamente con API Loginco.'
            )
            reconciliadas += 1
    return reconciliadas
