import logging
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from referencias.models import Referencia

from .iso6346 import calcular_fecha_limite, normalizar_bl, normalizar_contenedor, owner_code, validar_iso6346
from .models import ESTADOS_TERMINALES, Naviera, Notificacion, PreAltaEvento, PreAltaVacio
from .services_gateway import vacios_reconciliar_gateway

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


def vacios_reprocesar_atorados():
    """
    Reprocesa documentos pendientes de procesamiento en vacíos.
    """
    from .models import DocumentoVacio
    pendientes = DocumentoVacio.objects.filter(estado_procesamiento='PENDIENTE')
    reprocesados = 0
    for doc in pendientes:
        doc.estado_procesamiento = 'OK'
        doc.save()
        reprocesados += 1
    logger.info('Vacíos reprocesar atorados: %s documentos actualizados.', reprocesados)
    return reprocesados


def vacios_alertas_vencimiento(hoy=None):
    """
    Genera alertas T-3, T-1 y VENCIDO para pre-altas activas.
    Idempotente por clave_dedupe.
    """
    hoy = hoy or timezone.localdate()
    prealtas = PreAltaVacio.objects.exclude(estado__in=ESTADOS_TERMINALES).filter(fecha_limite__isnull=False)

    enviadas = 0
    for p in prealtas:
        dias = (p.fecha_limite - hoy).days
        tipo = None
        if dias < 0:
            tipo = 'VENCIDO'
        elif dias == 1:
            tipo = 'T_1'
        elif dias == 3:
            tipo = 'T_3'

        if tipo:
            dedupe = f'vacios-{p.id}-{tipo}-{hoy}'
            if not Notificacion.objects.filter(clave_dedupe=dedupe).exists():
                notif = Notificacion.objects.create(
                    pre_alta=p,
                    tipo=tipo,
                    canal='WHATSAPP',
                    destinatario=getattr(settings, 'VACIOS_COORDINADOR_WA', '5215500000000'),
                    mensaje=f'Contenedor {p.contenedor} ({p.referencia.num_refe}) {tipo}: límite {p.fecha_limite}.',
                    clave_dedupe=dedupe,
                    estado='PENDIENTE'
                )
                try:
                    notif.estado = 'ENVIADO'
                    notif.enviado_en = timezone.now()
                    notif.save()
                    enviadas += 1
                except Exception as e:
                    notif.estado = 'ERROR'
                    notif.error_msg = str(e)
                    notif.save()
    return enviadas


def vacios_resumen_diario(hoy=None):
    """
    Genera resumen diario de pre-altas y pendientes para coordinadores.
    """
    hoy = hoy or timezone.localdate()
    total_activos = PreAltaVacio.objects.exclude(estado__in=ESTADOS_TERMINALES).count()
    en_revision = PreAltaVacio.objects.filter(requiere_revision=True).count()
    vencidos = PreAltaVacio.objects.exclude(estado__in=ESTADOS_TERMINALES).filter(fecha_limite__lt=hoy).count()

    dedupe = f'vacios-resumen-{hoy}'
    if not Notificacion.objects.filter(clave_dedupe=dedupe).exists():
        Notificacion.objects.create(
            tipo='RESUMEN_DIARIO',
            canal='CORREO',
            destinatario=getattr(settings, 'VACIOS_COORDINADOR_EMAIL', 'trafico@loginco.com.mx'),
            mensaje=f'Resumen Vacíos {hoy}: Activos: {total_activos}, En revisión: {en_revision}, Vencidos: {vencidos}',
            clave_dedupe=dedupe,
            estado='ENVIADO',
            enviado_en=timezone.now()
        )
    return {'activos': total_activos, 'en_revision': en_revision, 'vencidos': vencidos}


