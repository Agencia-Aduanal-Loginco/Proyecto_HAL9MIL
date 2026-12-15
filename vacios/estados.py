"""
Maquina de estados de PreAltaVacio.

Toda transicion pasa por `transicionar()` y toda edicion de datos por
`actualizar_datos()`. Ambas validan, guardan y dejan evento en bitacora
dentro de una misma transaccion, con la fila bloqueada.
"""
from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from core.permisos import usuario_tiene_modulo

from .iso6346 import calcular_fecha_limite, normalizar_bl, validar_iso6346
from .models import ESTADOS_TERMINALES, PreAltaEvento, PreAltaVacio
from .services_verificacion_bl import aprobacion_vigente, verificar_bl

GRUPO_VACIOS = 'Vacios'

TRANSICIONES = {
    'SIN_AVISO': ('LISTA', 'REVISION_REQUERIDA', 'CANCELADA'),
    'REVISION_REQUERIDA': ('SIN_AVISO', 'LISTA', 'CANCELADA'),
    'LISTA': ('PREALTA_ENVIADA', 'PREALTA_CONFIRMADA', 'REVISION_REQUERIDA', 'CANCELADA'),
    'PREALTA_ENVIADA': ('PREALTA_CONFIRMADA', 'REVISION_REQUERIDA', 'CANCELADA'),
    'PREALTA_CONFIRMADA': ('TRASLADO_PROGRAMADO', 'REVISION_REQUERIDA', 'CANCELADA'),
    'TRASLADO_PROGRAMADO': ('ENTREGADA', 'REVISION_REQUERIDA'),
    'ENTREGADA': ('CERRADA', 'REVISION_REQUERIDA'),
    'CERRADA': (),
    'CANCELADA': (),
}

# Estados donde todavia se pueden corregir naviera, patio, B/L y dias libres.
ESTADOS_EDITABLES = ('SIN_AVISO', 'REVISION_REQUERIDA', 'LISTA')

# Transiciones que exigen un motivo escrito.
REQUIEREN_MOTIVO = ('REVISION_REQUERIDA', 'CANCELADA')

_ETIQUETAS = dict(PreAltaVacio.ESTADOS)


def puede_operar(user) -> bool:
    """Superusuario o miembro del grupo Vacios."""
    return usuario_tiene_modulo(user, GRUPO_VACIOS)


def transiciones_permitidas(pre_alta):
    return [(e, _ETIQUETAS[e]) for e in TRANSICIONES.get(pre_alta.estado, ())]


def faltantes_para_lista(pre_alta):
    """Lista de lo que impide pasar a LISTA. Vacia = se puede."""
    faltan = []
    if not validar_iso6346(pre_alta.contenedor):
        faltan.append('Número de contenedor inválido (ISO 6346)')
    if not pre_alta.naviera_id:
        faltan.append('Naviera')
    if not pre_alta.patio_id:
        faltan.append('Patio de devolución')
    if not pre_alta.bl:
        faltan.append('B/L')
    if not pre_alta.fecha_limite:
        faltan.append('Fecha límite (falta fecha de arribo o días libres)')
    if pre_alta.requiere_revision:
        faltan.append('Revisión pendiente')
    modo = getattr(settings, 'VACIOS_VERIFICACION_BL_MODO', 'SOMBRA').upper()
    if modo != 'SOMBRA':
        if pre_alta.verificacion_bl_estado not in ('OK', 'ADVERTENCIA') and not aprobacion_vigente(pre_alta):
            faltan.append('Verificación contra B/L de Glosa pendiente o con diferencias')
    return faltan


def _validar_reglas(actual, anterior, nuevo_estado, detalles):
    if nuevo_estado in REQUIEREN_MOTIVO and not detalles.strip():
        raise ValidationError('Indica el motivo.')

    if nuevo_estado == 'LISTA':
        faltan = faltantes_para_lista(actual)
        if faltan:
            raise ValidationError('No se puede marcar como lista. Falta: ' + ', '.join(faltan) + '.')

    if nuevo_estado in ('PREALTA_CONFIRMADA', 'TRASLADO_PROGRAMADO') and not actual.folio:
        raise ValidationError('Se requiere folio de pre-alta.')

    if nuevo_estado in ('ENTREGADA', 'CERRADA') and not actual.eir_archivo:
        raise ValidationError('Se requiere el EIR adjunto.')

    if nuevo_estado == 'CERRADA' and not actual.folio:
        raise ValidationError('No se puede cerrar sin folio de pre-alta.')


def transicionar(
    pre_alta,
    nuevo_estado: str,
    usuario=None,
    fuente: str = 'sistema',
    detalles: str = '',
    folio: str = None,
    eir=None,
):
    """
    Cambia el estado de una pre-alta validando:
    - que el estado exista y la transicion este permitida desde el actual;
    - que el usuario (si lo hay) pertenezca al grupo Vacios;
    - las reglas de cada estado (folio, EIR, datos completos, motivo).
    Si algo falla no se guarda nada.
    """
    if nuevo_estado not in _ETIQUETAS:
        raise ValidationError(f'Estado desconocido: {nuevo_estado}')
    if usuario is not None and not puede_operar(usuario):
        raise PermissionDenied('Solo el grupo Vacios puede modificar pre-altas.')

    detalles = detalles or ''

    if nuevo_estado == 'LISTA':
        verificar_bl(pre_alta, fuente='sistema')

    with transaction.atomic():
        actual = PreAltaVacio.objects.select_for_update().get(pk=pre_alta.pk)
        anterior = actual.estado

        if nuevo_estado not in TRANSICIONES.get(anterior, ()):
            raise ValidationError(
                f'No se permite pasar de {_ETIQUETAS.get(anterior, anterior)} '
                f'a {_ETIQUETAS[nuevo_estado]}.'
            )

        if folio is not None:
            actual.folio = folio.strip()
        if eir:
            actual.eir_archivo = eir

        # Salir de revision es el acto de aprobarla: queda registrado con usuario.
        if anterior == 'REVISION_REQUERIDA' and nuevo_estado != 'CANCELADA':
            actual.requiere_revision = False
            actual.motivos_revision = []
            # Una persona que libera una diferencia de B/L la aprueba mientras los datos no cambien.
            if usuario is not None and actual.verificacion_bl_estado == 'DISCREPANCIA':
                datos = dict(actual.verificacion_bl or {})
                datos.update({
                    'aprobado_por': usuario.get_username(),
                    'aprobado_en': timezone.now().isoformat(),
                    'aprobado_huella': actual.verificacion_bl_huella,
                })
                actual.verificacion_bl = datos

        _validar_reglas(actual, anterior, nuevo_estado, detalles)

        if nuevo_estado == 'REVISION_REQUERIDA':
            actual.requiere_revision = True
            actual.motivos_revision = list(actual.motivos_revision or []) + [detalles.strip()]

        actual.estado = nuevo_estado
        actual.save()

        PreAltaEvento.objects.create(
            pre_alta=actual,
            estado_anterior=anterior,
            estado_nuevo=nuevo_estado,
            usuario=usuario,
            fuente=fuente,
            detalles=detalles,
        )

    pre_alta.refresh_from_db()
    return pre_alta


def actualizar_datos(pre_alta, usuario, fuente='usuario', **campos):
    """
    Corrige naviera, patio, bl, dias_libres o fecha_arribo. Solo en estados
    editables. Recalcula fecha_limite y deja evento con el detalle del cambio.
    """
    if usuario is not None and not puede_operar(usuario):
        raise PermissionDenied('Solo el grupo Vacios puede modificar pre-altas.')

    permitidos = {'naviera', 'patio', 'bl', 'dias_libres', 'fecha_arribo'}
    desconocidos = set(campos) - permitidos
    if desconocidos:
        raise ValidationError(f'Campos no editables: {", ".join(sorted(desconocidos))}')

    with transaction.atomic():
        actual = PreAltaVacio.objects.select_for_update().get(pk=pre_alta.pk)
        if actual.estado not in ESTADOS_EDITABLES:
            raise ValidationError(
                f'Los datos no se pueden editar en estado {_ETIQUETAS[actual.estado]}.'
            )

        cambios = []
        if 'bl' in campos:
            campos['bl'] = normalizar_bl(campos['bl'] or '')
        if 'dias_libres' in campos and campos['dias_libres'] is not None:
            if int(campos['dias_libres']) < 1:
                raise ValidationError('Los días libres deben ser al menos 1.')
            campos['dias_libres'] = int(campos['dias_libres'])

        for campo, valor in campos.items():
            previo = getattr(actual, campo)
            if previo != valor:
                cambios.append(f'{campo}: {previo or "-"} -> {valor or "-"}')
                setattr(actual, campo, valor)
                if campo == 'dias_libres':
                    actual.fuente_dias_libres = 'MANUAL'
                if campo == 'fecha_arribo':
                    actual.fuente_fecha_inicio = 'MANUAL'

        # Si se asigna naviera y los dias libres venian del default, tomar los del catalogo.
        if (
            'naviera' in campos and actual.naviera
            and 'dias_libres' not in campos
            and actual.fuente_dias_libres in ('', 'DEFAULT')
        ):
            nuevos = actual.naviera.dias_libres_default
            if actual.dias_libres != nuevos:
                cambios.append(f'dias_libres: {actual.dias_libres or "-"} -> {nuevos} (catálogo)')
            actual.dias_libres = nuevos
            actual.fuente_dias_libres = 'NAVIERA_CATALOGO'

        if not cambios:
            return pre_alta

        actual.fecha_limite = calcular_fecha_limite(actual.fecha_arribo, actual.dias_libres)
        actual.save()

        PreAltaEvento.objects.create(
            pre_alta=actual,
            estado_anterior=actual.estado,
            estado_nuevo=actual.estado,
            usuario=usuario,
            fuente=fuente,
            detalles='Datos actualizados: ' + '; '.join(cambios),
        )

    # Cambiar B/L o naviera cambia el resultado del cruce contra el B/L de Glosa.
    if 'bl' in campos or 'naviera' in campos:
        verificar_bl(pre_alta, fuente='datos_actualizados')

    pre_alta.refresh_from_db()
    return pre_alta


__all__ = [
    'ESTADOS_TERMINALES', 'GRUPO_VACIOS', 'TRANSICIONES', 'ESTADOS_EDITABLES',
    'puede_operar', 'transiciones_permitidas', 'faltantes_para_lista',
    'transicionar', 'actualizar_datos',
]
