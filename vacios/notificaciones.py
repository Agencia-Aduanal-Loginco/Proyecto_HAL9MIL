"""
Envío de notificaciones de vacíos (WhatsApp por plantilla aprobada y correo).

Una Notificacion solo queda ENVIADA si el proveedor confirmó el envío
(Twilio devolvió SID o el correo salió sin error). Si falta configuración
queda PENDIENTE con el motivo; si el envío falla queda ERROR. Ambas se
reintentan en la siguiente corrida del job (la clave de dedupe impide
duplicar las que ya salieron).
"""
import logging

from django.conf import settings
from django.core.mail import send_mail
from django.utils import timezone

from .models import Notificacion

logger = logging.getLogger(__name__)

PENDIENTE = 'PENDIENTE'
ENVIADA = 'ENVIADO'
ERROR = 'ERROR'


def _lista(valor) -> list:
    if not valor:
        return []
    if isinstance(valor, (list, tuple)):
        return [v.strip() for v in valor if v and v.strip()]
    return [v.strip() for v in str(valor).split(',') if v.strip()]


def coordinadores_whatsapp() -> list:
    return _lista(getattr(settings, 'VACIOS_WHATSAPP_COORDINADORES', ''))


PERIODOS_REPORTE = ('diario', 'semanal', 'mensual')


def correos_reporte(periodo: str) -> list:
    """
    Correos que reciben el reporte de vacios del periodo: los Destinatario
    activos con recibe_vacios_<periodo> marcado (se administran en
    Reportes automaticos > Destinatarios). Para el diario se suman tambien
    los de VACIOS_EMAILS_RESUMEN, que era la configuracion anterior.
    """
    if periodo not in PERIODOS_REPORTE:
        raise ValueError(f'Periodo de reporte desconocido: {periodo}')
    from reportes.models import Destinatario
    correos = set(
        Destinatario.objects
        .filter(activo=True, **{f'recibe_vacios_{periodo}': True})
        .exclude(email='')
        .values_list('email', flat=True)
    )
    if periodo == 'diario':
        correos.update(_lista(getattr(settings, 'VACIOS_EMAILS_RESUMEN', '')))
    return sorted({c.strip().lower() for c in correos if c.strip()})


def correos_resumen() -> list:
    return correos_reporte('diario')


def variables_vencimiento(pre_alta) -> dict:
    """Variables de la plantilla TWILIO_CONTENT_SID_VACIO_VENCE (ver spec §10)."""
    return {
        '1': pre_alta.contenedor,
        '2': pre_alta.referencia.num_refe,
        '3': pre_alta.fecha_limite.strftime('%d/%m/%Y') if pre_alta.fecha_limite else '-',
        '4': pre_alta.get_estado_display(),
        '5': pre_alta.patio.nombre if pre_alta.patio else 'Sin patio',
    }


def _marcar(notif, estado, error=''):
    notif.estado = estado
    notif.error_msg = error
    if estado == ENVIADA:
        notif.enviado_en = timezone.now()
    notif.save(update_fields=['estado', 'error_msg', 'enviado_en'])


def enviar(notif) -> bool:
    """Intenta enviar; devuelve True solo si el proveedor confirmó el envío."""
    if notif.estado == ENVIADA:
        return True

    if notif.canal == 'WHATSAPP':
        content_sid = getattr(settings, 'TWILIO_CONTENT_SID_VACIO_VENCE', '')
        if not getattr(settings, 'TWILIO_ACCOUNT_SID', '') or not content_sid:
            _marcar(notif, PENDIENTE, 'Sin Twilio o sin plantilla aprobada (TWILIO_CONTENT_SID_VACIO_VENCE).')
            return False
        if not notif.pre_alta_id:
            _marcar(notif, ERROR, 'Notificación de WhatsApp sin pre-alta asociada.')
            return False
        from whatsapp.client import send_template
        res = send_template(notif.destinatario, content_sid, variables_vencimiento(notif.pre_alta))
        if res.get('sid'):
            _marcar(notif, ENVIADA)
            return True
        _marcar(notif, ERROR, 'Twilio no confirmó el envío (ver logs).')
        return False

    if notif.canal == 'CORREO':
        try:
            send_mail(
                subject=notif.mensaje.splitlines()[0][:150],
                message=notif.mensaje,
                from_email=settings.DEFAULT_FROM_EMAIL,
                recipient_list=[notif.destinatario],
            )
        except Exception as e:
            logger.error('Vacíos: error enviando correo a %s: %s', notif.destinatario, e)
            _marcar(notif, ERROR, str(e)[:500])
            return False
        _marcar(notif, ENVIADA)
        return True

    _marcar(notif, ERROR, f'Canal desconocido: {notif.canal}')
    return False


def obtener_o_crear(clave_dedupe, **campos):
    """Devuelve la notificación de esa clave (creándola si no existe)."""
    notif, _ = Notificacion.objects.get_or_create(clave_dedupe=clave_dedupe, defaults=campos)
    return notif
