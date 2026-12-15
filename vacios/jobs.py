import logging
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from referencias.models import Referencia

from .iso6346 import calcular_fecha_limite, normalizar_bl, normalizar_contenedor, owner_code, validar_iso6346
from .models import ESTADOS_TERMINALES, Naviera, PreAltaEvento, PreAltaVacio
from .notificaciones import (
    coordinadores_whatsapp, correos_reporte, correos_resumen, enviar, obtener_o_crear,
)
from .services_gateway import vacios_reconciliar_gateway  # noqa: F401  (lo registra el scheduler)
from .services_verificacion_bl import verificar_bl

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

            try:
                verificar_bl(pre, fuente=FUENTE_JOB)
            except Exception:  # noqa: BLE001 - la pre-alta ya quedó creada; el job horario reintenta
                logger.exception('Vacíos: error verificando B/L de la pre-alta nueva %s', pre.pk)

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


def entregas_en_periodo(inicio, fin):
    """
    Pre-altas entregadas entre inicio y fin (fechas locales, inclusivas),
    tomando la fecha del evento ENTREGADA de la bitacora. Devuelve una lista
    de (pre_alta, fecha_entrega) ordenada por fecha de entrega.
    """
    eventos = (
        PreAltaEvento.objects
        .filter(estado_nuevo='ENTREGADA', creado_en__date__gte=inicio, creado_en__date__lte=fin)
        .select_related('pre_alta__referencia', 'pre_alta__naviera')
        .order_by('creado_en')
    )
    por_prealta = {}
    for ev in eventos:
        # Si hubiera mas de un evento ENTREGADA, cuenta el ultimo.
        por_prealta[ev.pre_alta_id] = (ev.pre_alta, timezone.localtime(ev.creado_en).date())
    return sorted(por_prealta.values(), key=lambda par: (par[1], par[0].contenedor))


def _linea_entrega(pre, fecha_entrega):
    naviera = pre.naviera.nombre if pre.naviera else 'Sin naviera'
    if pre.fecha_limite:
        dif = (fecha_entrega - pre.fecha_limite).days
        cumplimiento = 'a tiempo' if dif <= 0 else f'FUERA {dif} día(s)'
        limite = f'{pre.fecha_limite:%d/%m/%Y}'
    else:
        cumplimiento = 'sin fecha límite'
        limite = '-'
    return (
        f'- {pre.contenedor} ({pre.referencia.num_refe}) {naviera}: '
        f'entregado {fecha_entrega:%d/%m/%Y}, límite {limite}, {cumplimiento}'
    )


def _resumen_entregas(entregas):
    """Conteos de cumplimiento sobre una lista de (pre_alta, fecha_entrega)."""
    a_tiempo = fuera = sin_fecha = 0
    for pre, fecha in entregas:
        if not pre.fecha_limite:
            sin_fecha += 1
        elif fecha <= pre.fecha_limite:
            a_tiempo += 1
        else:
            fuera += 1
    return {'entregados': len(entregas), 'a_tiempo': a_tiempo, 'fuera_de_tiempo': fuera, 'sin_fecha_limite': sin_fecha}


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

    ayer = hoy - timedelta(days=1)
    entregas_ayer = entregas_en_periodo(ayer, ayer)
    conteos['entregados_ayer'] = len(entregas_ayer)

    destinatarios = correos_resumen()
    if not destinatarios:
        logger.warning('Vacíos resumen: sin destinatarios (Destinatario.recibe_vacios_diario ni VACIOS_EMAILS_RESUMEN); no se envía correo.')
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
    abiertas = PreAltaVacio.objects.exclude(estado__in=ESTADOS_TERMINALES)
    conteos['sin_bl_glosa'] = abiertas.filter(verificacion_bl_estado='SIN_BL').count()
    conteos['diferencias_bl'] = abiertas.filter(verificacion_bl_estado='DISCREPANCIA').count()
    lineas += ['', f'Sin B/L en Glosa: {conteos["sin_bl_glosa"]}',
               f'Con diferencias de B/L: {conteos["diferencias_bl"]}']
    lineas += ['', f'Entregados ayer ({ayer:%d/%m/%Y}): {len(entregas_ayer)}']
    lineas += [_linea_entrega(p, f) for p, f in entregas_ayer]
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


def periodo_reporte(periodo, hoy):
    """(inicio, fin) del periodo cerrado anterior a hoy: semana lunes-domingo o mes calendario."""
    if periodo == 'semanal':
        inicio = hoy - timedelta(days=hoy.weekday() + 7)
        return inicio, inicio + timedelta(days=6)
    if periodo == 'mensual':
        fin = hoy.replace(day=1) - timedelta(days=1)
        return fin.replace(day=1), fin
    raise ValueError(f'Periodo de reporte desconocido: {periodo}')


def vacios_reporte_periodo(periodo, hoy=None):
    """
    Reporte semanal o mensual por correo a los Destinatario con
    recibe_vacios_<periodo>: entregados en el periodo (a tiempo / fuera de
    dias libres, con detalle) y pendientes al dia de hoy. La clave de dedupe
    es por periodo y correo, asi que correr el job dos veces no duplica.
    Devuelve los conteos.
    """
    hoy = hoy or timezone.localdate()
    inicio, fin = periodo_reporte(periodo, hoy)
    entregas = entregas_en_periodo(inicio, fin)
    conteos = _resumen_entregas(entregas)

    pendientes = PreAltaVacio.objects.exclude(estado__in=ESTADOS_TERMINALES + ('ENTREGADA',))
    conteos['pendientes'] = pendientes.count()
    conteos['pendientes_vencidos'] = pendientes.filter(fecha_limite__lt=hoy).count()

    destinatarios = correos_reporte(periodo)
    if not destinatarios:
        logger.info('Vacíos reporte %s: ningún Destinatario con recibe_vacios_%s; no se envía.', periodo, periodo)
        return conteos

    titulo = 'semanal' if periodo == 'semanal' else 'mensual'
    lineas = [
        f'Reporte {titulo} de vacíos {inicio:%d/%m/%Y} al {fin:%d/%m/%Y}',
        '',
        f'Entregados en el periodo: {conteos["entregados"]}',
        f'  A tiempo: {conteos["a_tiempo"]}',
        f'  Fuera de días libres: {conteos["fuera_de_tiempo"]}',
        f'  Sin fecha límite: {conteos["sin_fecha_limite"]}',
        '',
        f'Pendientes de entregar al {hoy:%d/%m/%Y}: {conteos["pendientes"]} '
        f'({conteos["pendientes_vencidos"]} ya vencidos)',
        '',
        'Detalle de entregados:',
    ]
    lineas += [_linea_entrega(p, f) for p, f in entregas] or ['- Ninguno']
    mensaje = '\n'.join(lineas)

    for correo in destinatarios:
        notif = obtener_o_crear(
            f'vacios-{periodo}-{inicio:%Y%m%d}-{correo}'[:100],
            tipo=f'REPORTE_{periodo.upper()}',
            canal='CORREO',
            destinatario=correo,
            mensaje=mensaje,
        )
        enviar(notif)
    return conteos


def vacios_reporte_semanal():
    return vacios_reporte_periodo('semanal')


def vacios_reporte_mensual():
    return vacios_reporte_periodo('mensual')


def pre_altas_por_verificar_bl(ahora=None):
    """Pre-altas abiertas sin resultado definitivo o con verificación de más de 24 h."""
    from django.db.models import Q
    ahora = ahora or timezone.now()
    return (
        PreAltaVacio.objects
        .exclude(estado__in=ESTADOS_TERMINALES)
        .filter(
            Q(verificacion_bl_estado__in=['PENDIENTE', 'BL_EN_PROCESO', 'SIN_BL'])
            | Q(verificacion_bl_en__isnull=True)
            | Q(verificacion_bl_en__lt=ahora - timedelta(hours=24))
        )
        .select_related('referencia', 'naviera', 'contenedor_casa')
    )


def vacios_verificar_bl():
    """
    Job horario: re-verifica contra el B/L de Glosa. Si los datos no cambiaron
    la huella evita trabajo y eventos; así también recoge cambios del sync de CASA.
    Devuelve cuántas pre-altas revisó.
    """
    revisadas = 0
    for pre in pre_altas_por_verificar_bl():
        try:
            verificar_bl(pre, fuente='job_verificar_bl')
        except Exception:  # noqa: BLE001 - una pre-alta con error no detiene a las demás
            logger.exception('Vacíos: error verificando B/L de la pre-alta %s', pre.pk)
        revisadas += 1
    return revisadas
