import base64
import hashlib
import hmac
import logging

from django.conf import settings
from django.db import IntegrityError, transaction
from django.http import HttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .models import CorreoEntrante, DocumentoVacio

logger = logging.getLogger(__name__)


def _credenciales_validas(request) -> bool:
    """Basic Auth contra VACIOS_INBOUND_USER / VACIOS_INBOUND_PASS (comparación en tiempo constante)."""
    usuario = getattr(settings, 'VACIOS_INBOUND_USER', '')
    clave = getattr(settings, 'VACIOS_INBOUND_PASS', '')
    encabezado = request.META.get('HTTP_AUTHORIZATION', '')
    if not encabezado.startswith('Basic '):
        return False
    try:
        recibido = base64.b64decode(encabezado[6:]).decode('utf-8')
    except (ValueError, UnicodeDecodeError):
        return False
    return hmac.compare_digest(recibido, f'{usuario}:{clave}')


@csrf_exempt
@require_POST
def sendgrid_inbound_webhook(request):
    """
    Webhook SendGrid Inbound Parse: guarda el correo y sus adjuntos.

    - Protegido con Basic Auth (configurar la URL en SendGrid como
      https://USUARIO:CLAVE@dominio/vacios/inbound/). Sin credenciales
      configuradas responde 503 y no guarda nada.
    - Idempotente por Message-ID; adjuntos repetidos (mismo hash) se guardan una vez.
    - El correo queda procesado=False: la clasificación (Jev) y la lectura
      (Claude) son el siguiente paso de la Fase 2.
    """
    if not (getattr(settings, 'VACIOS_INBOUND_USER', '') and getattr(settings, 'VACIOS_INBOUND_PASS', '')):
        logger.error('Vacíos inbound: VACIOS_INBOUND_USER/PASS no configurados; correo rechazado.')
        return HttpResponse('Inbound no configurado', status=503)
    if not _credenciales_validas(request):
        respuesta = HttpResponse('No autorizado', status=401)
        respuesta['WWW-Authenticate'] = 'Basic realm="vacios-inbound"'
        return respuesta

    sender = request.POST.get('from', '')
    to = request.POST.get('to', '')
    subject = request.POST.get('subject', '')
    text = request.POST.get('text', '')
    html = request.POST.get('html', '')

    message_id = ''
    for line in request.POST.get('headers', '').splitlines():
        if line.lower().startswith('message-id:'):
            message_id = line.split(':', 1)[1].strip()
            break
    if not message_id:
        unique_str = f'{sender}-{to}-{subject}-{text[:500]}'
        message_id = 'sin-id-' + hashlib.sha256(unique_str.encode('utf-8')).hexdigest()

    if CorreoEntrante.objects.filter(message_id=message_id).exists():
        logger.info('Correo entrante duplicado ignorado (Message-ID: %s).', message_id)
        return HttpResponse('OK (Duplicate ignored)', status=200)

    try:
        with transaction.atomic():
            correo = CorreoEntrante.objects.create(
                message_id=message_id,
                remitente=sender[:255],
                destinatario=to[:255],
                asunto=subject[:255],
                cuerpo_texto=text,
                cuerpo_html=html,
            )
            vistos = set()
            for f in request.FILES.values():
                datos = f.read()
                h = hashlib.sha256(datos).hexdigest()
                if h in vistos:
                    continue
                vistos.add(h)
                f.seek(0)
                DocumentoVacio.objects.create(
                    correo=correo,
                    archivo=f,
                    hash_archivo=h,
                    estado_procesamiento='PENDIENTE',
                )
    except IntegrityError:
        # SendGrid reintentó en paralelo y el otro request ya lo guardó.
        return HttpResponse('OK (Duplicate ignored)', status=200)

    return HttpResponse('OK', status=200)
