import hashlib
import logging
from django.http import HttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from .models import CorreoEntrante, DocumentoVacio

logger = logging.getLogger(__name__)


@csrf_exempt
@require_POST
def sendgrid_inbound_webhook(request):
    """
    Webhook SendGrid Inbound Parse para ingesta automatizada de correos y adjuntos.
    Idempotente por Message-ID.
    """
    sender = request.POST.get('from', '')
    to = request.POST.get('to', '')
    subject = request.POST.get('subject', '')
    text = request.POST.get('text', '')
    html = request.POST.get('html', '')

    headers_str = request.POST.get('headers', '')
    message_id = ''
    for line in headers_str.splitlines():
        if line.lower().startswith('message-id:'):
            message_id = line.split(':', 1)[1].strip()
            break
    if not message_id:
        unique_str = f'{sender}-{to}-{subject}-{text[:50]}'
        message_id = hashlib.sha256(unique_str.encode('utf-8')).hexdigest()

    if CorreoEntrante.objects.filter(message_id=message_id).exists():
        logger.info('Correo entrante duplicado ignorado (Message-ID: %s).', message_id)
        return HttpResponse('OK (Duplicate ignored)', status=200)

    correo = CorreoEntrante.objects.create(
        message_id=message_id,
        remitente=sender,
        destinatario=to,
        asunto=subject,
        cuerpo_texto=text,
        cuerpo_html=html,
    )

    for key, f in request.FILES.items():
        file_bytes = f.read()
        h = hashlib.sha256(file_bytes).hexdigest()
        DocumentoVacio.objects.create(
            correo=correo,
            archivo=f,
            hash_archivo=h,
            estado_procesamiento='PENDIENTE',
        )

    correo.procesado = True
    correo.save()
    return HttpResponse('OK', status=200)
