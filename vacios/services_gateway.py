"""
Pasarela (gateway) hacia la API de Loginco para pre-altas de vacíos.

Reglas:
- Si la API no está configurada (LOGINCO_API_URL y LOGINCO_API_KEY), no se
  envía nada ni se inventa un folio: la pre-alta se queda como está y el
  folio se captura a mano (gateway manual).
- Todo cambio de estado pasa por vacios.estados.transicionar, que valida y
  deja bitácora.
"""
import hashlib
import logging

import requests
from django.conf import settings
from django.core.exceptions import ValidationError

from .estados import transicionar
from .models import PreAltaVacio

logger = logging.getLogger(__name__)

FUENTE_RECONCILIAR = 'job_reconciliar'


def gateway_configurado() -> bool:
    return bool(getattr(settings, 'LOGINCO_API_URL', '') and getattr(settings, 'LOGINCO_API_KEY', ''))


def clave_idempotencia(pre_alta) -> str:
    """Estable para el mismo ciclo: reenviar nunca crea un segundo registro en Loginco."""
    base = f'{pre_alta.pk}-{pre_alta.contenedor}-{pre_alta.referencia.num_refe}'
    return hashlib.sha256(base.encode('utf-8')).hexdigest()


class LogincoApiGateway:
    """Gateway API Loginco con Idempotency-Key y manejo de errores 4xx/5xx."""

    def __init__(self):
        self.base_url = getattr(settings, 'LOGINCO_API_URL', '').rstrip('/')
        self.api_key = getattr(settings, 'LOGINCO_API_KEY', '')

    def enviar_prealta(self, pre_alta) -> dict:
        if not gateway_configurado():
            return {'exito': False, 'configurado': False, 'error': 'API de Loginco no configurada.'}

        headers = {
            'Authorization': f'Bearer {self.api_key}',
            'Idempotency-Key': clave_idempotencia(pre_alta),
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

        try:
            resp = requests.post(f'{self.base_url}/vacios/prealtas', json=payload, headers=headers, timeout=30)
        except requests.RequestException as e:
            logger.warning('Loginco API sin respuesta (pre-alta %s): %s', pre_alta.pk, e)
            return {'exito': False, 'error': str(e), 'reintentar': True}

        if resp.status_code in (200, 201):
            try:
                folio = str(resp.json().get('folio') or '').strip()
            except ValueError:
                folio = ''
            if not folio:
                logger.error('Loginco API respondió %s sin folio (pre-alta %s).', resp.status_code, pre_alta.pk)
                return {'exito': False, 'error': 'Respuesta sin folio.', 'reintentar': True,
                        'status_code': resp.status_code}
            return {'exito': True, 'folio': folio, 'status_code': resp.status_code}

        if 400 <= resp.status_code < 500:
            logger.error('Loginco API rechazó la pre-alta %s: %s %s', pre_alta.pk, resp.status_code, resp.text[:500])
            return {'exito': False, 'error': resp.text[:500], 'status_code': resp.status_code}

        logger.warning('Loginco API %s, se reintentará (pre-alta %s).', resp.status_code, pre_alta.pk)
        return {'exito': False, 'error': resp.text[:500], 'status_code': resp.status_code, 'reintentar': True}


def vacios_reconciliar_gateway():
    """
    Envía (o reenvía, con la misma Idempotency-Key) las pre-altas en
    PREALTA_ENVIADA y aplica la respuesta:
    - folio recibido  -> PREALTA_CONFIRMADA
    - rechazo 4xx     -> REVISION_REQUERIDA con el motivo
    - 5xx / red       -> se queda igual y se reintenta en la siguiente corrida
    Sin API configurada no hace nada.
    """
    if not gateway_configurado():
        logger.debug('Vacíos reconciliar: API de Loginco no configurada; sin cambios.')
        return 0

    gateway = LogincoApiGateway()
    confirmadas = 0
    pendientes = PreAltaVacio.objects.filter(estado='PREALTA_ENVIADA').select_related('referencia', 'naviera', 'patio')
    for p in pendientes:
        res = gateway.enviar_prealta(p)
        try:
            if res.get('exito'):
                transicionar(p, 'PREALTA_CONFIRMADA', fuente=FUENTE_RECONCILIAR, folio=res['folio'],
                             detalles=f'Folio {res["folio"]} recibido de la API de Loginco.')
                confirmadas += 1
            elif not res.get('reintentar'):
                transicionar(p, 'REVISION_REQUERIDA', fuente=FUENTE_RECONCILIAR,
                             detalles=f'Loginco rechazó la pre-alta (HTTP {res.get("status_code")}): {res.get("error", "")}')
        except ValidationError as e:
            logger.warning('Vacíos reconciliar: no se pudo actualizar la pre-alta %s: %s', p.pk, e)
    return confirmadas
