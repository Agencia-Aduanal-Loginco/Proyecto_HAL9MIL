import logging
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from referencias.models import Referencia

from .iso6346 import calcular_fecha_limite, normalizar_bl, normalizar_contenedor, owner_code, validar_iso6346
from .models import ESTADOS_TERMINALES, Naviera, PreAltaEvento, PreAltaVacio
from .notificaciones import (
    coordinadores_whatsapp, correos_resumen, enviar, obtener_o_crear,
)
from .services_gateway import vacios_reconciliar_gateway  # noqa: F401  (lo registra el scheduler)

logger = logging.getLogger(__name__)

FUENTE_JOB = 'job_detectar_sin_aviso'


def _dias_libres_default():
    return int(getattr(settings, 'VACIOS_DIAS_LIBRES_DEFAULT', 7))


def _ventana_dias():
    return int(getattr(settings, 'VACIOS_DIAS_VENTANA_DETECCION', 30))


def _mapa_owner_codes():
    """{'MSCU': <Naviera MSC>, ...} con navieras activas."""
    mapa = {}
    for naviera in Naviera.objects.filter(activo=True):
        for code in naviera.lista_owner_codes():
            mapa.setdefault(code, naviera)
    return mapa


def _bl_de_referencia(ref):
    """Master BL si existe; si no, la primera guia."""
    guias = list(ref.guias.all())
    master = [g for g in guias if (g.tipo_guia or '').upper() == 'M']
    elegida = (master or guias or [None])[0]
    return normalizar_bl(elegida.numero_guia) if elegida else ''


def vacios_detectar_sin_aviso(hoy=None):
    """
    Crea una pre-alta por cada contenedor de una referencia con pago real
    (num_operacion y linea_captura llenos) en la ventana de detección, que no
    sea rectificacion y que aun no tenga pre-alta.

    - Contenedor con digito verificador invalido o referencia sin fecha de
      arribo: se crea en REVISION_REQUERIDA con el motivo; nunca se descarta.
    - Contenedor que ya tiene un ciclo abierto en otra referencia: no se
      duplica (lo impide la restriccion unica); se cuenta como conflicto.

    Devuelve el numero de pre-altas creadas.
    """
    hoy = hoy or timezone.localdate()
    desde = hoy - timedelta(days=_ventana_dias())

    refs = (
        Referencia.objects
        .filter(fecha_pago__gte=desde, es_rectificacion=False)
        .exclude(num_operacion='')
        .exclude(linea_captura='')
        .prefetch_related('contenedores', 'guias')
    )

    navieras = _mapa_owner_codes()
    ya_tienen_ciclo = set(PreAltaVacio.objects.values_list('referencia_id', 'contenedor'))
    activos = set(
        PreAltaVacio.objects.exclude(estado__in=ESTADOS_TERMINALES).values_list('contenedor', flat=True)
    )

    creados = 0
    en_revision = 0
    conflictos = 0

    for ref in refs:
        bl = _bl_de_referencia(ref)
        for cont in ref.contenedores.all():
            num = normalizar_contenedor(cont.num_cont)
            if not num or (ref.id, num) in ya_tienen_ciclo:
                continue
            if num in activos:
                conflictos += 1
                logger.warning('Vacíos: %s ya tiene un ciclo abierto; no se crea otro para %s', num, ref.num_refe)
                continue

            motivos = []
            if not validar_iso6346(num):
                motivos.append(f'Contenedor {num} con dígito verificador inválido (ISO 6346): revisar captura en CASA.')

            naviera = navieras.get(owner_code(num))
            if naviera:
                dias, fuente_dias = naviera.dias_libres_default, 'NAVIERA_CATALOGO'
            else:
                dias, fuente_dias = _dias_libres_default(), 'DEFAULT'

            if ref.fecha_arribo:
                fecha_limite = calcular_fecha_limite(ref.fecha_arribo, dias)
                fuente_inicio = 'CASA_ARRIBO'
            else:
                fecha_limite = None
                fuente_inicio = ''
                motivos.append('La referencia no tiene fecha de arribo en CASA: no se puede calcular la fecha límite.')

            estado = 'REVISION_REQUERIDA' if motivos else 'SIN_AVISO'

            try:
                with transaction.atomic():
                    pre = PreAltaVacio.objects.create(
                        referencia=ref,
                        contenedor=num,
                        contenedor_casa=cont,
                        naviera=naviera,
                        bl=bl,
                        estado=estado,
                        fecha_arribo=ref.fecha_arribo,
                        fuente_fecha_inicio=fuente_inicio,
                        dias_libres=dias,
                        fuente_dias_libres=fuente_dias,
                        fecha_limite=fecha_limite,
                        requiere_revision=bool(motivos),
                        motivos_revision=motivos,
                    )
                    PreAltaEvento.objects.create(
                        pre_alta=pre,
                        estado_anterior='',
                        estado_nuevo=estado,
                        fuente=FUENTE_JOB,
                        detalles=' '.join(motivos) or 'Detectado desde CASA sin aviso de naviera.',
                    )
            except IntegrityError:
                # Otro proceso lo creo al mismo tiempo; la restriccion unica lo protege.
                conflictos += 1
                continue

            ya_tienen_ciclo.add((ref.id, num))
            activos.add(num)
            creados += 1
            if motivos:
                en_revision += 1

    logger.info(
        'Vacíos detectar_sin_aviso: %s creadas (%s en revisión), %s conflictos.',
        creados, en_revision, conflictos,
    )
    return creados



def _tipo_alerta(dias_restantes):
    if dias_restantes < 0:
        return 'VENCIDO'
    return {0: 'T_0', 1: 'T_1', 3: 'T_3'}.get(dias_restantes)


def vacios_alertas_vencimiento(hoy=None):
    """
    Alertas T-3, T-1, día 0 y VENCIDO (diaria hasta que se cierre) por
    WhatsApp a VACIOS_WHATSAPP_COORDINADORES, con la plantilla aprobada.

    La clave de dedupe es por pre-alta, tipo, día y destinatario: correr el
    job dos veces el mismo día no duplica lo que ya salió, y reintenta lo
    que quedó PENDIENTE o ERROR.

    Devuelve cuántas se confirmaron como enviadas en esta corrida.
    """
    hoy = hoy or timezone.localdate()
    destinatarios = coordinadores_whatsapp()
    if not destinatarios:
        logger.warning('Vacíos alertas: VACIOS_WHATSAPP_COORDINADORES vacío; no se generan alertas.')
        return 0

    prealtas = (
        PreAltaVacio.objects
        .exclude(estado__in=ESTADOS_TERMINALES)
        .filter(fecha_limite__isnull=False)
        .select_related('referencia', 'patio')
    )
    enviadas = 0
    for p in prealtas:
        tipo = _tipo_alerta((p.fecha_limite - hoy).days)
        if not tipo:
            continue
        for numero in destinatarios:
            notif = obtener_o_crear(
                f'vacios-{p.pk}-{tipo}-{hoy:%Y%m%d}-{numero}',
                pre_alta=p,
                tipo=tipo,
                canal='WHATSAPP',
                destinatario=numero,
                mensaje=f'Contenedor {p.contenedor} ({p.referencia.num_refe}) {tipo}: límite {p.fecha_limite:%d/%m/%Y}.',
            )
            if notif.estado != 'ENVIADO' and enviar(notif):
                enviadas += 1
    return enviadas


def vacios_resumen_diario(hoy=None):
    """
    Resumen diario por correo a VACIOS_EMAILS_RESUMEN: activas, en revisión,
    vencidas y lo que vence hoy o mañana. Devuelve los conteos.
    """
    hoy = hoy or timezone.localdate()
    activas = PreAltaVacio.objects.exclude(estado__in=ESTADOS_TERMINALES)
    conteos = {
        'activos': activas.count(),
        'en_revision': activas.filter(requiere_revision=True).count(),
        'vencidos': activas.filter(fecha_limite__lt=hoy).count(),
    }
    por_vencer = list(
        activas.filter(fecha_limite__gte=hoy, fecha_limite__lte=hoy + timedelta(days=1))
        .select_related('referencia').order_by('fecha_limite')
    )

    destinatarios = correos_resumen()
    if not destinatarios:
        logger.warning('Vacíos resumen: VACIOS_EMAILS_RESUMEN vacío; no se envía correo.')
        return conteos

    lineas = [
        f'Resumen de vacíos {hoy:%d/%m/%Y}',
        '',
        f'Activas: {conteos["activos"]}',
        f'En revisión: {conteos["en_revision"]}',
        f'Vencidas sin entregar: {conteos["vencidos"]}',
        '',
        'Vencen hoy o mañana:',
    ]
    lineas += [
        f'- {p.contenedor} ({p.referencia.num_refe}) límite {p.fecha_limite:%d/%m/%Y}, {p.get_estado_display()}'
        for p in por_vencer
    ] or ['- Ninguno']
    mensaje = '\n'.join(lineas)

    for correo in destinatarios:
        notif = obtener_o_crear(
            f'vacios-resumen-{hoy:%Y%m%d}-{correo}',
            tipo='RESUMEN_DIARIO',
            canal='CORREO',
            destinatario=correo,
            mensaje=mensaje,
        )
        enviar(notif)
    return conteos
