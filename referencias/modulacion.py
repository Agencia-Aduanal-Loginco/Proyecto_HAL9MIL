"""
Notificación de modulación DODA: PDF, correo (SendGrid Web API) y push por
contenedor a BitacoraKasu. Se dispara desde referencias/sync_views.py vía
transaction.on_commit, después de que el sync crea DODAs nuevas.

Ninguna falla de email o de push debe interrumpir el procesamiento del resto
de las DODAs — cada una se procesa de forma aislada.
"""
import base64
import hashlib
import io
import logging

from django.conf import settings
from django.utils import timezone
from reportlab.pdfgen import canvas
from sendgrid import SendGridAPIClient
from sendgrid.helpers.mail import (
    Attachment, CustomArg, Disposition, FileContent, FileName, FileType, Mail,
)

from core.capturistas import resolver_destinatario

from .bitacorakasu_client import BitacoraKasuError, enviar_modulacion
from .models import EnvioModulacion

logger = logging.getLogger(__name__)

AGENCIA = 'LOGINCO'


def _generar_pdf_doda(doda):
    """PDF 'Pedimento + DODA para imprimir'.

    Contenido: num_doda, terminal_nombre, y por cada DodaReferencia.referencia
    del DODA: num_pedimento, nombre_cliente y sus contenedores. Mismo patrón
    de canvas de reportlab que finanzas/cuenta_gastos_envio.py.
    """
    buffer = io.BytesIO()
    ancho, alto = 612, 792  # carta
    c = canvas.Canvas(buffer, pagesize=(ancho, alto))
    y = alto - 50

    c.setFont('Helvetica-Bold', 14)
    c.drawString(40, y, f'DODA {doda.num_doda or doda.id_doda}')
    y -= 22
    c.setFont('Helvetica', 10)
    c.drawString(40, y, f'Terminal portuaria: {doda.terminal_nombre}')
    y -= 30

    referencias = (
        doda.referencias_doda.select_related('referencia')
        .prefetch_related('referencia__contenedores')
        .all()
    )
    for doda_ref in referencias:
        referencia = doda_ref.referencia
        if referencia is None:
            continue
        if y < 90:
            c.showPage()
            y = alto - 50
            c.setFont('Helvetica', 10)
        c.setFont('Helvetica-Bold', 11)
        c.drawString(40, y, f'Pedimento: {referencia.num_pedimento}')
        y -= 16
        c.setFont('Helvetica', 10)
        c.drawString(40, y, f'Cliente: {referencia.nombre_cliente}')
        y -= 16
        contenedores = ', '.join(
            ct.num_cont for ct in referencia.contenedores.all()
        ) or '(sin contenedores)'
        c.drawString(40, y, f'Contenedores: {contenedores}')
        y -= 26

    c.save()
    return buffer.getvalue()


def _registrar_error(envio, campo, mensaje):
    setattr(envio, campo, 'ERROR')
    envio.error_detalle = (
        f'{envio.error_detalle}\n{mensaje}' if envio.error_detalle else mensaje
    )


def _enviar_email_modulacion(doda, destinatario, envio):
    """Envía el correo de modulación (con PDF adjunto) al destinatario.

    Reusa el patrón SendGrid Web API de enviar_cuenta_gastos en
    finanzas/cuenta_gastos_envio.py. Nunca propaga: en fallo deja
    envio.email_estado='ERROR' con el detalle y retorna False.
    """
    email, nombre = destinatario
    try:
        pdf_bytes = _generar_pdf_doda(doda)
        nombre_pdf = f"DODA_{(doda.num_doda or str(doda.id_doda)).replace('/', '-')}.pdf"

        botones = ''.join(
            f'<p><a href="{url}">Completar carril y horarios de terminal — '
            f'contenedor {num_cont}</a></p>'
            for num_cont, url in sorted(envio.links_completar.items())
        )

        mensaje = Mail(
            from_email=settings.DEFAULT_FROM_EMAIL,
            to_emails=email,
            subject=f'Modulación DODA {doda.num_doda} — inicia extracción de contenedor',
            html_content=(
                f'<p>Estimado(a) {nombre},</p>'
                f'<p>Se generó la DODA <strong>{doda.num_doda}</strong> en la terminal '
                f'<strong>{doda.terminal_nombre}</strong>. Favor de iniciar la solicitud '
                f'de extracción del contenedor.</p>'
                f'<p>Se adjunta el pedimento + DODA para imprimir.</p>'
                f'{botones}'
                f'<p>{settings.NOMBRE_AGENCIA}</p>'
            ),
        )
        mensaje.attachment = Attachment(
            FileContent(base64.b64encode(pdf_bytes).decode()),
            FileName(nombre_pdf),
            FileType('application/pdf'),
            Disposition('attachment'),
        )
        mensaje.custom_arg = CustomArg('envio_modulacion_id', str(envio.pk))

        respuesta = SendGridAPIClient(settings.SENDGRID_API_KEY).send(mensaje)
        if respuesta.status_code >= 400:
            raise RuntimeError(f'SendGrid respondió status {respuesta.status_code}')

        envio.sg_message_id = respuesta.headers.get('X-Message-Id', '') or ''
        envio.email_estado = 'ENVIADO'
        logger.info('[Modulacion] Email DODA %s enviado a %s (envio %s)',
                    doda.num_doda, email, envio.pk)
        return True
    except Exception as e:
        _registrar_error(envio, 'email_estado', f'email: {e}')
        logger.error('[Modulacion] Error enviando email de modulación DODA %s: %s',
                     doda.num_doda, e)
        return False


def _push_bitacorakasu(doda, envio):
    """POST a BitacoraKasu por cada expediente de extracción (es_kasu=True) del DODA.

    Un fallo en un contenedor no aborta los demás. Si algún POST falla, el
    push_estado general queda en ERROR con el detalle de los que fallaron;
    si no había contenedores que enviar, también queda en ERROR (nada que
    confirmar). Nunca propaga BitacoraKasuError.

    Además recolecta, en envio.links_completar, el `completar_datos_url` que
    BitacoraKasu regresa por cada contenedor cuya terminal lo requiere (merge
    sobre lo que ya hubiera de una corrida anterior — un reintento parcial no
    debe perder los links de los contenedores que no se reintentan).
    """
    from .models import ExpedienteExtraccion
    from .sync_views import _recalcular_expedientes

    fallidos = []
    enviados = 0
    links = {}

    _recalcular_expedientes()
    expedientes = (
        ExpedienteExtraccion.objects.filter(doda=doda, es_kasu=True)
        .select_related('referencia', 'contenedor', 'aviso_contenedor__aviso')
        .all()
    )
    for exp in expedientes:
        referencia = exp.referencia
        contenedor = exp.contenedor
        if referencia is None or contenedor is None:
            continue
        aviso_cont = exp.aviso_contenedor
        aviso = aviso_cont.aviso if aviso_cont else None

        placa = aviso.num_placa if aviso else ''
        tag_cruce = aviso.tag_cruce if aviso else ''
        gafete_operador = aviso.gafete if aviso else ''
        candado = aviso_cont.candado if aviso_cont else ''
        acuse_avc = aviso.acuse_avc if aviso else ''
        fecha_vigencia_avc = aviso.fecha_vigencia.strftime('%Y-%m-%d') if (aviso and aviso.fecha_vigencia) else ''
        id_cruce = str(aviso.id_cruce) if (aviso and aviso.id_cruce is not None) else ''

        hash_str = f"{placa}:{tag_cruce}:{gafete_operador}:{candado}"
        hash_datos_avc = hashlib.sha256(hash_str.encode('utf-8')).hexdigest()[:12]

        idempotency_key = f"{exp.clave}:{exp.estado_documental}:{id_cruce}:{hash_datos_avc}"

        payload = {
            'agencia': AGENCIA,
            'terminal_portuaria': doda.terminal_nombre,
            'tipo_contenedor': contenedor.tipo,
            # peso_toneladas es requerido por BitacoraKasu (ver
            # REQUIRED_FIELDS en su views_api.py) — si Firebird no trae
            # peso_bruto, mandar '' hace que el push falle y la DODA
            # quede en ERROR para siempre. Se manda '0' para que el
            # registro sí entre y el personal de Kasu lo detecte y
            # verifique el dato manualmente.
            'peso_toneladas': (
                str(referencia.peso_bruto) if referencia.peso_bruto is not None else '0'
            ),
            'peso_kg': int(referencia.peso_kg) if referencia.peso_kg is not None else 0,
            'peso_confirmado': referencia.peso_bruto is not None,
            'contenedor': contenedor.num_cont,
            'cliente': referencia.nombre_cliente,
            'cliente_clave': referencia.cve_cliente,
            'cliente_rfc': exp.rfc_importador,
            'num_refe': referencia.num_refe,
            'num_pedimento': referencia.num_pedimento,
            'num_doda': doda.num_doda,
            'fecha_doda': doda.fecha_doda.strftime('%Y-%m-%d') if doda.fecha_doda else '',
            'clave_expediente': exp.clave,
            'estado_documental': exp.estado_documental,
            'acuse_avc': acuse_avc,
            'fecha_vigencia_avc': fecha_vigencia_avc,
            'placa': placa,
            'tag_cruce': tag_cruce,
            'gafete_operador': gafete_operador,
            'candado': candado,
            'candados': aviso_cont.candados if aviso_cont else [],
            'idempotency_key': idempotency_key,
        }
        try:
            respuesta = enviar_modulacion(payload)
            enviados += 1
            # enviar_modulacion sólo lanza BitacoraKasuError por errores
            # HTTP/transporte/JSON-inválido — un 2xx con body JSON válido
            # pero no-dict (p.ej. `true` o una lista) no cae ahí. El push
            # ya fue exitoso; si el body no tiene forma de dict, sólo se
            # omite la captura del link (no hay completar_datos_url que leer).
            url = respuesta.get('completar_datos_url') if isinstance(respuesta, dict) else None
            if url:
                links[contenedor.num_cont] = url
        except BitacoraKasuError as e:
            fallidos.append(f'{contenedor.num_cont}: {e}')
            logger.error(
                '[Modulacion] Error push contenedor %s (DODA %s) a BitacoraKasu: %s',
                contenedor.num_cont, doda.num_doda, e,
            )

    if links:
        envio.links_completar = {**envio.links_completar, **links}

    if fallidos:
        _registrar_error(envio, 'push_estado', 'push: ' + '; '.join(fallidos))
        return False
    if enviados == 0:
        _registrar_error(envio, 'push_estado', 'push: sin expedientes Kasu para enviar')
        return False

    envio.push_estado = 'ENVIADO'
    logger.info('[Modulacion] Push BitacoraKasu DODA %s: %s expediente(s) enviados',
                doda.num_doda, enviados)
    return True


def _procesar_email(doda, envio):
    """Intenta enviar el email de modulación para `doda`, registrando el
    resultado en `envio`. Retorna True si quedó ENVIADO."""
    destinatario = resolver_destinatario(doda.cve_capt)
    if destinatario is None:
        _registrar_error(envio, 'email_estado', 'sin destinatario resuelto')
        logger.warning(
            '[Modulacion] Sin destinatario resuelto para DODA %s (cve_capt=%s)',
            doda.num_doda, doda.cve_capt,
        )
        return False
    return _enviar_email_modulacion(doda, destinatario, envio)


def _procesar_push(doda, envio):
    """Intenta el push por contenedor a BitacoraKasu, registrando el
    resultado en `envio`. Retorna True si quedó ENVIADO."""
    return _push_bitacorakasu(doda, envio)


def _procesar_doda(doda, solo_push=False):
    envio = EnvioModulacion.objects.create(doda=doda)

    if _procesar_push(doda, envio):
        doda.modulacion_enviada_en = timezone.now()

    # El email se procesa después del push para poder incluir, en su
    # contenido, los links de envio.links_completar que el push acaba de
    # recolectar (ver _enviar_email_modulacion).
    if not solo_push and _procesar_email(doda, envio):
        doda.notificado_en = timezone.now()

    envio.save()

    update_fields = [
        campo for campo in ('notificado_en', 'modulacion_enviada_en')
        if getattr(doda, campo) is not None
    ]
    if update_fields:
        doda.save(update_fields=update_fields)


def reintentar_envio(envio, solo_push=False):
    """Reintenta, sobre un `EnvioModulacion` ya existente, sólo las partes
    (email y/o push) que no hayan quedado ENVIADO — es decir, ERROR o
    PENDIENTE (nunca intentadas, p.ej. el proceso murió entre el create() y
    el save() del resultado) — sin duplicar envíos ya exitosos ni crear un
    nuevo EnvioModulacion.

    solo_push=True omite por completo el reintento de email — email_estado
    se deja tal cual (sigue en ERROR/PENDIENTE, disponible para un reintento
    posterior sin esta bandera). Útil cuando la causa raíz que se corrigió
    fue del lado del push (p.ej. tipo_contenedor) y no se quiere disparar de
    golpe una tanda grande de correos acumulados por otra causa (p.ej. faltaba
    PerfilUsuario) al mismo tiempo.

    Usado por el management command `reintentar_modulacion`. Retorna True si,
    al terminar, push_estado no quedó en ERROR (y, cuando no es solo_push,
    tampoco email_estado).
    """
    doda = envio.doda
    update_fields = []

    if envio.push_estado != 'ENVIADO':
        if _procesar_push(doda, envio):
            doda.modulacion_enviada_en = timezone.now()
            update_fields.append('modulacion_enviada_en')

    # El email se procesa después del push — ver nota en _procesar_doda.
    if not solo_push and envio.email_estado != 'ENVIADO':
        if _procesar_email(doda, envio):
            doda.notificado_en = timezone.now()
            update_fields.append('notificado_en')

    envio.save()
    if update_fields:
        doda.save(update_fields=update_fields)

    if solo_push:
        return envio.push_estado != 'ERROR'
    return envio.email_estado != 'ERROR' and envio.push_estado != 'ERROR'


def procesar_dodas_nuevas(dodas_creadas):
    """Procesa DODAs recién creadas por el sync: correo + push por contenedor.

    Se llama desde sync_views.sync_endpoint vía transaction.on_commit, para
    correr después del commit del sync y no bloquearlo ni corromperlo si
    falla el envío. Cada DODA se procesa de forma aislada: una excepción no
    esperada al procesar una no debe impedir procesar las demás.
    """
    for doda in dodas_creadas:
        try:
            _procesar_doda(doda)
        except Exception as e:
            logger.error('[Modulacion] Error inesperado procesando DODA %s: %s',
                         getattr(doda, 'id_doda', '?'), e)
