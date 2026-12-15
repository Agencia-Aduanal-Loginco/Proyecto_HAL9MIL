from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import models
from django.db.models import F, OuterRef, Subquery
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.dateparse import parse_date

from .estados import (
    ESTADOS_EDITABLES,
    actualizar_datos,
    faltantes_para_lista,
    puede_operar,
    transicionar,
    transiciones_permitidas,
)
from .metricas import calcular_metricas_vacios
from .models import Naviera, Patio, PreAltaEvento, PreAltaVacio
from .services_verificacion_bl import aprobacion_vigente, verificar_bl


def _mensaje_error(exc):
    if isinstance(exc, ValidationError):
        return ' '.join(exc.messages)
    return str(exc)


COLUMNAS_ESTADO = [
    ('SIN_AVISO', 'Sin Aviso'),
    ('REVISION_REQUERIDA', 'Revisión Requerida'),
    ('LISTA', 'Lista'),
    ('PREALTA_ENVIADA', 'Enviada'),
    ('PREALTA_CONFIRMADA', 'Confirmada'),
    ('TRASLADO_PROGRAMADO', 'Traslado Programado'),
    ('ENTREGADA', 'Entregada'),
    ('CERRADA', 'Cerrada'),
    ('CANCELADA', 'Cancelada'),
]

# Pestañas del tablero: (clave, etiqueta, estados que incluye; None = todos)
ESTADOS_ENTREGADAS = ('ENTREGADA', 'CERRADA')
PESTANAS = [
    ('prealta', 'Lista de pre-alta', ('LISTA',)),
    ('entregadas', 'Entregadas', ESTADOS_ENTREGADAS),
    ('historial', 'Historial', None),
]


@login_required
def vacios_dashboard_view(request):
    """
    Tablero de pre-altas de vacíos con tres pestañas:
    - prealta: solo las que están en LISTA, listas para dar de alta (orden por fecha límite).
    - entregadas: ENTREGADA y CERRADA, con fecha de entrega de la bitácora.
    - historial: todo, incluidas las canceladas.
    """
    pestanas = {clave: estados for clave, _, estados in PESTANAS}
    tab = request.GET.get('tab', 'prealta')
    if tab not in pestanas:
        tab = 'prealta'
    estados_tab = pestanas[tab]

    estado_filtro = request.GET.get('estado', '')
    naviera_filtro = request.GET.get('naviera', '')
    bl_filtro = request.GET.get('verificacion_bl', '')
    q = request.GET.get('q', '')

    base = PreAltaVacio.objects.all()
    if naviera_filtro:
        base = base.filter(naviera_id=naviera_filtro)
    if bl_filtro in dict(PreAltaVacio.ESTADOS_VERIFICACION_BL):
        base = base.filter(verificacion_bl_estado=bl_filtro)
    else:
        bl_filtro = ''
    if q:
        base = base.filter(
            models.Q(contenedor__icontains=q) |
            models.Q(referencia__num_refe__icontains=q) |
            models.Q(folio__icontains=q) |
            models.Q(bl__icontains=q)
        )

    # Conteos por pestaña con los mismos filtros de búsqueda y naviera.
    conteos = {
        clave: (base.filter(estado__in=estados) if estados else base).count()
        for clave, _, estados in PESTANAS
    }

    qs = base.select_related('referencia', 'naviera', 'patio')
    if estados_tab:
        qs = qs.filter(estado__in=estados_tab)
    columnas = [(c, l) for c, l in COLUMNAS_ESTADO if not estados_tab or c in estados_tab]
    if estado_filtro and estado_filtro in dict(columnas):
        qs = qs.filter(estado=estado_filtro)
    else:
        estado_filtro = ''

    entrega = (
        PreAltaEvento.objects
        .filter(pre_alta=OuterRef('pk'), estado_nuevo='ENTREGADA')
        .order_by('-creado_en')
        .values('creado_en')[:1]
    )
    qs = qs.annotate(fecha_entrega=Subquery(entrega))

    if tab == 'prealta':
        qs = qs.order_by(F('fecha_limite').asc(nulls_last=True), 'contenedor')
    elif tab == 'entregadas':
        qs = qs.order_by(F('fecha_entrega').desc(nulls_last=True), '-actualizado_en')
    else:
        qs = qs.order_by('-creado_en')

    context = {
        'prealtas': qs,
        'columnas': columnas,
        'pestanas': [(clave, etiqueta, conteos[clave]) for clave, etiqueta, _ in PESTANAS],
        'tab': tab,
        'navieras': Naviera.objects.filter(activo=True),
        'patios': Patio.objects.filter(activo=True),
        'estado_filtro': estado_filtro,
        'naviera_filtro': naviera_filtro,
        'bl_filtro': bl_filtro,
        'estados_verificacion_bl': PreAltaVacio.ESTADOS_VERIFICACION_BL,
        'q': q,
        'en_revision': PreAltaVacio.objects.filter(estado='REVISION_REQUERIDA').count(),
    }
    return render(request, 'vacios/dashboard.html', context)


def _procesar_accion(request, vacio):
    accion = request.POST.get('accion')
    usuario = request.user
    detalles = request.POST.get('detalles', '').strip()

    if accion == 'capturar_folio':
        folio = request.POST.get('folio', '').strip()
        transicionar(vacio, 'PREALTA_CONFIRMADA', usuario=usuario, fuente='usuario',
                     folio=folio, detalles=f'Captura manual de folio: {folio}')
        return f'Folio {folio} registrado y pre-alta confirmada.'

    if accion == 'programar_traslado':
        transicionar(vacio, 'TRASLADO_PROGRAMADO', usuario=usuario, fuente='usuario',
                     detalles=detalles or 'Traslado programado')
        return 'Traslado programado.'

    if accion == 'registrar_entrega':
        eir = request.FILES.get('eir_archivo')
        transicionar(vacio, 'ENTREGADA', usuario=usuario, fuente='usuario',
                     eir=eir, detalles=detalles or 'Entrega registrada con EIR')
        return 'Entrega registrada con EIR.'

    if accion == 'cerrar':
        transicionar(vacio, 'CERRADA', usuario=usuario, fuente='usuario',
                     detalles=detalles or 'Cerrada con evidencia completa')
        return 'Pre-alta cerrada.'

    if accion == 'cambiar_estado':
        nuevo = request.POST.get('nuevo_estado', '')
        transicionar(vacio, nuevo, usuario=usuario, fuente='usuario',
                     detalles=detalles or f'Cambio manual a {nuevo}')
        return f'Estado cambiado a {vacio.get_estado_display()}.'

    if accion == 'actualizar_datos':
        campos = {}
        naviera_id = request.POST.get('naviera')
        patio_id = request.POST.get('patio')
        campos['naviera'] = Naviera.objects.filter(pk=naviera_id).first() if naviera_id else None
        campos['patio'] = Patio.objects.filter(pk=patio_id).first() if patio_id else None
        campos['bl'] = request.POST.get('bl', '')
        dias = request.POST.get('dias_libres', '').strip()
        if dias:
            if not dias.isdigit():
                raise ValidationError('Los días libres deben ser un número entero.')
            campos['dias_libres'] = int(dias)
        fecha = request.POST.get('fecha_arribo', '').strip()
        if fecha:
            fecha_parseada = parse_date(fecha)
            if not fecha_parseada:
                raise ValidationError('Fecha de arribo inválida.')
            campos['fecha_arribo'] = fecha_parseada
        actualizar_datos(vacio, usuario, **campos)
        return 'Datos actualizados.'

    if accion == 'reverificar_bl':
        vacio = verificar_bl(vacio, fuente='usuario', forzar=True)
        return f'Verificación contra B/L de Glosa: {vacio.get_verificacion_bl_estado_display()}.'

    raise ValidationError('Acción no reconocida.')


@login_required
def vacio_detalle_view(request, pk):
    vacio = get_object_or_404(
        PreAltaVacio.objects.select_related('referencia', 'naviera', 'patio'), pk=pk
    )
    operador = puede_operar(request.user)

    if request.method == 'POST':
        if not operador:
            messages.error(request, 'Solo el grupo Vacios puede modificar pre-altas.')
            return redirect('vacios:vacio_detalle', pk=vacio.pk)
        try:
            messages.success(request, _procesar_accion(request, vacio))
        except (ValidationError, PermissionDenied) as e:
            messages.error(request, _mensaje_error(e))
        return redirect('vacios:vacio_detalle', pk=vacio.pk)

    context = {
        'vacio': vacio,
        'eventos': vacio.eventos.select_related('usuario').all(),
        'transiciones': transiciones_permitidas(vacio),
        'faltantes_lista': faltantes_para_lista(vacio),
        'puede_operar': operador,
        'editable': vacio.estado in ESTADOS_EDITABLES,
        'navieras': Naviera.objects.filter(activo=True),
        'patios': Patio.objects.filter(activo=True),
        'reglas_bl': (vacio.verificacion_bl or {}).get('reglas', []),
        'aprobacion_bl_vigente': aprobacion_vigente(vacio),
    }
    return render(request, 'vacios/detalle.html', context)


@login_required
def vacios_dashboard_metricas_view(request):
    metricas = calcular_metricas_vacios()
    context = {
        'metricas': metricas,
    }
    return render(request, 'vacios/dashboard_metricas.html', context)
