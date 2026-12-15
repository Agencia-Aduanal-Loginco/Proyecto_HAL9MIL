"""
Servicio de verificación de pre-altas de vacíos contra B/L de Glosa IA (Reglas B1-B12).
"""
import hashlib
import json
import logging
import re

from datetime import date

from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.db import transaction

from core.normalizacion import misma_guia, norm_guia, norm_texto
from vacios.iso6346 import normalizar_contenedor, validar_iso6346
from vacios.models import ESTADOS_TERMINALES, PreAltaEvento, PreAltaVacio
from vacios.notificaciones import coordinadores_whatsapp, enviar, obtener_o_crear

logger = logging.getLogger(__name__)

# Motivos que solo puede liberar una persona: diferencias de contenedor y consolidadas.
CODIGOS_SOLO_PERSONA = {'B5', 'B6', 'B10', 'B12'}
_RE_CODIGO = re.compile(r'\[BL-(B\d+)\]')


def codigos_motivo(motivo):
    """Todos los códigos [BL-Bn] de un motivo (un motivo viejo puede traer varios unidos)."""
    return set(_RE_CODIGO.findall(motivo or ''))


def liberable_por_sistema(motivos):
    """True si todos los motivos son de la verificación y ninguno es de contenedor/consolidada."""
    if not motivos:
        return False
    for m in motivos:
        codigos = codigos_motivo(m)
        if not codigos or codigos & CODIGOS_SOLO_PERSONA:
            return False
    return True


def aprobacion_vigente(pre_alta):
    """Una persona aprobó la diferencia actual y los datos no han cambiado desde entonces."""
    datos = pre_alta.verificacion_bl or {}
    huella = datos.get('aprobado_huella')
    return bool(huella) and huella == pre_alta.verificacion_bl_huella


def _fecha_desde():
    valor = getattr(settings, 'VACIOS_VERIFICACION_BL_DESDE', '') or ''
    if isinstance(valor, date):
        return valor
    try:
        return date.fromisoformat(str(valor).strip()) if str(valor).strip() else None
    except ValueError:
        logger.warning('VACIOS_VERIFICACION_BL_DESDE inválida: %r', valor)
        return None


def aplica_modo_activo(pre_alta):
    """En modo ACTIVO solo se mueven las pre-altas creadas desde VACIOS_VERIFICACION_BL_DESDE."""
    desde = _fecha_desde()
    if not desde or not pre_alta.creado_en:
        return True
    return timezone.localtime(pre_alta.creado_en).date() >= desde


def verificacion_bl_huella(pre_alta):
    """
    Calcula un hash SHA-256 de los datos usados para la verificación:
    - Pre-alta: id, contenedor, bl, naviera_id
    - Referencia / Guías CASA: lista ordenada de (tipo_guia, numero_guia)
    - Contenedores CASA: lista ordenada de num_cont
    - Documentos BL en Glosa: lista ordenada de (id, hash_sha256, procesamiento_estado, creado_en, datos_extraidos)
    """
    ref = pre_alta.referencia
    guias = sorted(ref.guias.values_list('tipo_guia', 'numero_guia'))
    cont_casa = sorted(ref.contenedores.values_list('num_cont', flat=True))
    bl_docs = sorted(
        ref.documentos_glosa.filter(tipo_documento='BL', activo=True)
        .values_list('id', 'hash_sha256', 'procesamiento_estado', 'creado_en', 'datos_extraidos')
    )
    payload = {
        'pre_alta_id': pre_alta.id,
        'contenedor': pre_alta.contenedor,
        'bl': pre_alta.bl,
        'naviera_id': pre_alta.naviera_id,
        'guias': list(guias),
        'cont_casa': list(cont_casa),
        'bl_docs': [[d[0], d[1], d[2], str(d[3]), json.dumps(d[4], sort_keys=True, default=str)] for d in bl_docs],
    }
    raw = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


def verificar_bl_reglas(pre_alta, documentos_bl):
    """
    Evalúa las reglas B1 a B12 y regresa una lista de dicts con el resultado de cada regla:
    [{'codigo': 'B1', 'estado': 'OK'|'ADVERTENCIA'|'FALLA', 'valor_casa': ..., 'valor_bl': ..., 'valor_prealta': ..., 'mensaje': ...}, ...]
    """
    reglas = []

    # B1: La referencia tiene al menos un B/L activo en Glosa
    b1_ok = bool(documentos_bl)
    reglas.append({
        'codigo': 'B1',
        'estado': 'OK' if b1_ok else 'FALLA',
        'valor_casa': '',
        'valor_bl': str(len(documentos_bl)),
        'valor_prealta': '',
        'mensaje': 'B/L activo encontrado en Glosa.' if b1_ok else '[BL-B1] La referencia no tiene B/L en Glosa.',
    })
    if not b1_ok:
        return reglas

    # B2: Ningún B/L activo quedó en ERROR y su clasificación no requiere revisión
    b2_falla = False
    b2_msg = 'B/L procesados correctamente.'
    for doc in documentos_bl:
        if doc.procesamiento_estado == 'ERROR' or doc.requiere_revision:
            b2_falla = True
            b2_msg = f'[BL-B2] El documento B/L #{doc.id} está en estado {doc.procesamiento_estado} o requiere revisión.'
            break
    reglas.append({
        'codigo': 'B2',
        'estado': 'FALLA' if b2_falla else 'OK',
        'valor_casa': '',
        'valor_bl': ','.join(d.procesamiento_estado for d in documentos_bl),
        'valor_prealta': '',
        'mensaje': b2_msg,
    })

    # Recolectar datos de todos los B/L activos
    bls_leidos = []
    contenedores_bl_dict = {}
    navieras_bl = set()
    for doc in documentos_bl:
        datos = doc.datos_extraidos or {}
        num_bl = datos.get('numero_bl')
        if num_bl:
            bls_leidos.append(num_bl)
        nav = datos.get('naviera')
        if nav:
            navieras_bl.add(norm_texto(nav))
        for cont in (datos.get('contenedores') or []):
            num_c = normalizar_contenedor(cont.get('numero'))
            if num_c:
                contenedores_bl_dict[num_c] = cont

    # B3: numero_bl leído corresponde a la guía master de CASA (GuiaBL.tipo_guia = 'M') usando misma_guia
    guias_m_casa = list(
        pre_alta.referencia.guias.filter(tipo_guia__iexact='M')
        .values_list('numero_guia', flat=True)
    )
    b3_ok = False
    valor_bl_str = ' / '.join(bls_leidos)
    valor_casa_str = ' / '.join(guias_m_casa)
    if guias_m_casa and bls_leidos:
        for g_casa in guias_m_casa:
            for b_leido in bls_leidos:
                if misma_guia(g_casa, b_leido):
                    b3_ok = True
                    break
            if b3_ok:
                break
    reglas.append({
        'codigo': 'B3',
        'estado': 'OK' if b3_ok else 'FALLA',
        'valor_casa': valor_casa_str,
        'valor_bl': valor_bl_str,
        'valor_prealta': '',
        'mensaje': 'El número de B/L coincide con la guía master de CASA.' if b3_ok else '[BL-B3] El B/L del documento no coincide con la guía master de CASA.',
    })

    # B4: pre_alta.bl corresponde a numero_bl leído (misma_guia)
    b4_ok = False
    if pre_alta.bl and bls_leidos:
        for b_leido in bls_leidos:
            if misma_guia(pre_alta.bl, b_leido):
                b4_ok = True
                break
    reglas.append({
        'codigo': 'B4',
        'estado': 'OK' if b4_ok else 'FALLA',
        'valor_casa': '',
        'valor_bl': valor_bl_str,
        'valor_prealta': pre_alta.bl,
        'mensaje': 'El B/L de la pre-alta coincide con el B/L del documento.' if b4_ok else '[BL-B4] El B/L de la pre-alta no coincide con el B/L del documento.',
    })

    # B5: pre_alta.contenedor aparece exacto (normalizado) en los contenedores del B/L
    cont_norm_pre = normalizar_contenedor(pre_alta.contenedor)
    b5_ok = cont_norm_pre in contenedores_bl_dict
    reglas.append({
        'codigo': 'B5',
        'estado': 'OK' if b5_ok else 'FALLA',
        'valor_casa': pre_alta.contenedor,
        'valor_bl': 'Presente' if b5_ok else 'Ausente',
        'valor_prealta': pre_alta.contenedor,
        'mensaje': f'El contenedor {pre_alta.contenedor} aparece en el B/L.' if b5_ok else f'[BL-B5] El contenedor {pre_alta.contenedor} no aparece en el B/L.',
    })

    # B6: Los contenedores del B/L y los de CASA (ref.contenedores) son el mismo conjunto
    cont_casa_set = set(normalizar_contenedor(c.num_cont) for c in pre_alta.referencia.contenedores.all())
    cont_bl_set = set(contenedores_bl_dict.keys())

    b6_faltantes_en_bl = cont_casa_set - cont_bl_set
    b6_extra_en_bl = cont_bl_set - cont_casa_set

    b6_estado = 'OK'
    b6_msg = 'Los contenedores de CASA y B/L coinciden.'
    if cont_norm_pre in b6_faltantes_en_bl:
        b6_estado = 'FALLA'
        b6_msg = f'[BL-B6] El contenedor {pre_alta.contenedor} está en CASA pero no en el B/L.'
    elif b6_extra_en_bl:
        b6_estado = 'ADVERTENCIA'
        b6_msg = f'[BL-B6] CASA puede estar desfasado: el B/L incluye contenedores que no están en CASA ({", ".join(b6_extra_en_bl)}).'
    reglas.append({
        'codigo': 'B6',
        'estado': b6_estado,
        'valor_casa': ','.join(sorted(cont_casa_set)),
        'valor_bl': ','.join(sorted(cont_bl_set)),
        'valor_prealta': pre_alta.contenedor,
        'mensaje': b6_msg,
    })

    # B7: La naviera leída del B/L corresponde a pre_alta.naviera (por nombre normalizado o alias del catálogo)
    b7_estado = 'OK'
    b7_msg = 'La naviera coincide.'
    naviera_pre = pre_alta.naviera
    navieras_bl_norm = navieras_bl
    if navieras_bl_norm:
        if naviera_pre:
            validos = {norm_texto(naviera_pre.nombre), norm_texto(naviera_pre.code)} | set(naviera_pre.lista_alias())
            coincide = any(n in validos for n in navieras_bl_norm)
            if not coincide:
                b7_estado = 'FALLA'
                b7_msg = f'[BL-B7] La naviera del B/L ({", ".join(navieras_bl_norm)}) no coincide con la naviera de la pre-alta ({naviera_pre.nombre}).'
        else:
            b7_estado = 'ADVERTENCIA'
            b7_msg = '[BL-B7] La pre-alta no tiene naviera asignada, pero el B/L indica naviera.'
    else:
        b7_estado = 'ADVERTENCIA'
        b7_msg = '[BL-B7] El B/L no indica naviera o no se pudo reconocer.'

    reglas.append({
        'codigo': 'B7',
        'estado': b7_estado,
        'valor_casa': naviera_pre.nombre if naviera_pre else '',
        'valor_bl': ' / '.join(navieras_bl),
        'valor_prealta': naviera_pre.nombre if naviera_pre else '',
        'mensaje': b7_msg,
    })

    # B8: El prefijo del contenedor (owner code) está en naviera.owner_codes (Desactivada por ahora)
    reglas.append({
        'codigo': 'B8',
        'estado': 'OK',
        'valor_casa': '',
        'valor_bl': '',
        'valor_prealta': '',
        'mensaje': 'Regla B8 (owner codes) desactivada.',
    })

    # B9: Si hay varios B/L activos, sus números no se contradicen entre sí (todos los pares compatibles)
    norm_bls = sorted({norm_guia(n) for n in bls_leidos if norm_guia(n)})
    b9_ok = all(
        misma_guia(a, b)
        for i, a in enumerate(norm_bls)
        for b in norm_bls[i + 1:]
    )
    reglas.append({
        'codigo': 'B9',
        'estado': 'OK' if b9_ok else 'FALLA',
        'valor_casa': '',
        'valor_bl': ' / '.join(bls_leidos),
        'valor_prealta': '',
        'mensaje': 'Los números de B/L múltiples son consistentes.' if b9_ok else '[BL-B9] Hay múltiples B/L activos con números contradictorios.',
    })

    # B10: El contenedor de la pre-alta no tiene advertencias de extracción
    b10_estado = 'OK'
    b10_msg = 'Sin advertencias de extracción de contenedor.'
    if not validar_iso6346(pre_alta.contenedor):
        b10_estado = 'FALLA'
        b10_msg = f'[BL-B10] El contenedor {pre_alta.contenedor} tiene dígito verificador inválido.'
    else:
        cont_data = contenedores_bl_dict.get(cont_norm_pre, {})
        if cont_data.get('apariciones', 1) > 1 and (cont_data.get('peso_bruto_kg') is None or cont_data.get('bultos') is None):
            b10_estado = 'ADVERTENCIA'
            b10_msg = f'[BL-B10] El contenedor {pre_alta.contenedor} aparece varias veces en el B/L y a alguna aparición le falta bulto o peso.'
    reglas.append({
        'codigo': 'B10',
        'estado': b10_estado,
        'valor_casa': '',
        'valor_bl': '',
        'valor_prealta': pre_alta.contenedor,
        'mensaje': b10_msg,
    })

    # B11: Tipo de contenedor del B/L equivale al de CASA tras normalizar
    b11_estado = 'OK'
    b11_msg = 'Tipo de contenedor coincide.'
    tipo_casa = norm_texto(pre_alta.contenedor_casa.tipo) if pre_alta.contenedor_casa else ''
    cont_bl_data = contenedores_bl_dict.get(cont_norm_pre, {})
    tipo_bl = norm_texto(cont_bl_data.get('tipo'))
    if tipo_casa and tipo_bl:
        norm_tc = re.sub(r'[^A-Z0-9]', '', tipo_casa)
        norm_tb = re.sub(r'[^A-Z0-9]', '', tipo_bl)
        if norm_tc != norm_tb:
            b11_estado = 'ADVERTENCIA'
            b11_msg = f'[BL-B11] El tipo de contenedor en B/L ({tipo_bl}) difiere del de CASA ({tipo_casa}).'
    reglas.append({
        'codigo': 'B11',
        'estado': b11_estado,
        'valor_casa': tipo_casa,
        'valor_bl': tipo_bl,
        'valor_prealta': '',
        'mensaje': b11_msg,
    })

    # B12: La referencia no es consolidada: tiene una sola guía master en CASA y ninguna guía house
    guias_m_count = pre_alta.referencia.guias.filter(tipo_guia__iexact='M').count()
    guias_h_count = pre_alta.referencia.guias.filter(tipo_guia__iexact='H').count()
    b12_ok = (guias_m_count == 1 and guias_h_count == 0)
    reglas.append({
        'codigo': 'B12',
        'estado': 'OK' if b12_ok else 'FALLA',
        'valor_casa': f'M:{guias_m_count}, H:{guias_h_count}',
        'valor_bl': '',
        'valor_prealta': '',
        'mensaje': 'Referencia no consolidada.' if b12_ok else '[BL-B12] Referencia consolidada: verificación manual.',
    })

    return reglas


def calcular_estado_global(documentos_bl, reglas):
    for doc in documentos_bl:
        if doc.procesamiento_estado in ('PENDIENTE', 'PROCESANDO'):
            return 'BL_EN_PROCESO'

    b1 = next((r for r in reglas if r['codigo'] == 'B1'), None)
    if not b1 or b1['estado'] == 'FALLA':
        return 'SIN_BL'

    if any(r['estado'] == 'FALLA' for r in reglas):
        return 'DISCREPANCIA'

    if any(r['estado'] == 'ADVERTENCIA' for r in reglas):
        return 'ADVERTENCIA'

    return 'OK'


def verificar_bl(pre_alta, fuente='verificacion_bl', forzar=False):
    """
    Ejecuta la verificación de B/L para una pre-alta de vacío.
    Gestiona cambios de estado y notificaciones según el modo configurado.
    Si los datos no cambiaron (misma huella) no hace nada, salvo forzar=True.
    """
    modo = getattr(settings, 'VACIOS_VERIFICACION_BL_MODO', 'SOMBRA').upper()

    pre_alta.refresh_from_db()
    if pre_alta.estado in ESTADOS_TERMINALES and pre_alta.verificacion_bl_estado != 'PENDIENTE' and not forzar:
        return pre_alta

    documentos_bl = list(
        pre_alta.referencia.documentos_glosa
        .filter(tipo_documento='BL', activo=True)
    )

    huella = verificacion_bl_huella(pre_alta)

    if (not forzar and pre_alta.verificacion_bl_huella == huella
            and pre_alta.verificacion_bl_estado != 'PENDIENTE'):
        return pre_alta

    reglas = verificar_bl_reglas(pre_alta, documentos_bl)
    estado_global = calcular_estado_global(documentos_bl, reglas)

    datos_verificacion = {
        'reglas': reglas,
        'documentos_bl': [d.id for d in documentos_bl],
        'numero_bl': ' / '.join([d.datos_extraidos.get('numero_bl', '') for d in documentos_bl if d.datos_extraidos.get('numero_bl')]),
        'verificado_en': timezone.now().isoformat(),
    }

    with transaction.atomic():
        actual = PreAltaVacio.objects.select_for_update().get(pk=pre_alta.pk)

        # La aprobación de una persona solo vale mientras los datos sean los mismos.
        previo = actual.verificacion_bl or {}
        if previo.get('aprobado_huella') == huella:
            for k in ('aprobado_por', 'aprobado_en', 'aprobado_huella'):
                datos_verificacion[k] = previo.get(k)
        aprobado = datos_verificacion.get('aprobado_huella') == huella

        actual.verificacion_bl_estado = estado_global
        actual.verificacion_bl = datos_verificacion
        actual.verificacion_bl_en = timezone.now()
        actual.verificacion_bl_huella = huella
        actual.save(update_fields=[
            'verificacion_bl_estado', 'verificacion_bl', 'verificacion_bl_en', 'verificacion_bl_huella'
        ])

        PreAltaEvento.objects.create(
            pre_alta=actual,
            estado_anterior=actual.estado,
            estado_nuevo=actual.estado,
            fuente=fuente,
            detalles=f'Verificación B/L: {estado_global}. Reglas evaluadas: {len(reglas)}.',
        )

        if modo == 'ACTIVO' and aplica_modo_activo(actual) and actual.estado not in ESTADOS_TERMINALES:
            _aplicar_resultado(actual, reglas, estado_global, huella, aprobado)

    pre_alta.refresh_from_db()
    return pre_alta


def _aplicar_resultado(actual, reglas, estado_global, huella, aprobado):
    from vacios.estados import transicionar

    motivos_nuevos = [r['mensaje'] for r in reglas if r['estado'] == 'FALLA']

    if estado_global in ('SIN_BL', 'DISCREPANCIA'):
        if aprobado:
            return  # Una persona ya aprobó exactamente esta diferencia.
        if actual.estado in ('SIN_AVISO', 'LISTA', 'PREALTA_ENVIADA', 'PREALTA_CONFIRMADA', 'TRASLADO_PROGRAMADO'):
            estaba_afuera = actual.estado in ('PREALTA_ENVIADA', 'PREALTA_CONFIRMADA', 'TRASLADO_PROGRAMADO')
            detalle_motivos = '; '.join(motivos_nuevos)
            previos = list(actual.motivos_revision or [])
            transicionar(actual, 'REVISION_REQUERIDA', fuente='verificacion_bl', detalles=detalle_motivos)
            # Un motivo por regla, para poder decidir la liberación regla por regla.
            PreAltaVacio.objects.filter(pk=actual.pk).update(motivos_revision=previos + motivos_nuevos)
            if estaba_afuera:
                for numero in coordinadores_whatsapp():
                    notif = obtener_o_crear(
                        f'vacios-bl-disc-{actual.pk}-{huella[:12]}-{numero}'[:100],
                        pre_alta=actual,
                        tipo='BL_DISCREPANCIA',
                        canal='WHATSAPP',
                        destinatario=numero,
                        mensaje=f'Discrepancia B/L en contenedor {actual.contenedor} ({actual.referencia.num_refe}): {detalle_motivos}',
                    )
                    if notif.estado != 'ENVIADO':
                        enviar(notif)
        elif actual.estado == 'REVISION_REQUERIDA':
            existentes = list(actual.motivos_revision or [])
            agregar = [m for m in motivos_nuevos if m not in existentes]
            if agregar:
                actual.motivos_revision = existentes + agregar
                actual.requiere_revision = True
                actual.save(update_fields=['motivos_revision', 'requiere_revision'])
        return

    if estado_global in ('OK', 'ADVERTENCIA') and actual.estado == 'REVISION_REQUERIDA':
        if not liberable_por_sistema(actual.motivos_revision or []):
            return
        ev_anterior = (
            actual.eventos
            .filter(estado_nuevo='REVISION_REQUERIDA')
            .exclude(estado_anterior='REVISION_REQUERIDA')
            .order_by('-creado_en', '-pk')
            .first()
        )
        destinos = ['SIN_AVISO']
        if ev_anterior and ev_anterior.estado_anterior == 'LISTA':
            destinos = ['LISTA', 'SIN_AVISO']
        for destino in destinos:
            try:
                transicionar(
                    actual, destino, fuente='verificacion_bl',
                    detalles='Verificación de B/L corregida: liberada por el sistema.',
                )
                return
            except ValidationError as e:
                # Regresar a LISTA puede fallar por otro dato (patio, fecha límite): queda en SIN_AVISO.
                logger.info('Vacíos: no se pudo liberar %s a %s: %s', actual.pk, destino, e)


def verificar_bl_referencia(referencia, fuente='verificacion_bl'):
    """
    Ejecuta verificación de B/L para todas las pre-altas activas de una referencia.
    """
    prealtas = referencia.prealtas_vacios.exclude(estado__in=ESTADOS_TERMINALES)
    for pre in prealtas:
        try:
            verificar_bl(pre, fuente=fuente)
        except Exception:  # noqa: BLE001 - una pre-alta con error no detiene a las demás
            logger.exception('Vacíos: error verificando B/L de la pre-alta %s', pre.pk)
