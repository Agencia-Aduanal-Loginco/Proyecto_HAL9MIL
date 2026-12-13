from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import models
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
from .models import Naviera, Patio, PreAltaVacio


def _mensaje_error(exc):
    if isinstance(exc, ValidationError):
        return ' '.join(exc.messages)
    return str(exc)


@login_required
def vacios_dashboard_view(request):
    """
    Tablero y listado de pre-altas de vacíos.
    """
    estado_filtro = request.GET.get('estado', '')
    naviera_filtro = request.GET.get('naviera', '')
    q = request.GET.get('q', '')

    qs = PreAltaVacio.objects.select_related('referencia', 'naviera', 'patio').all()
    if estado_filtro:
        qs = qs.filter(estado=estado_filtro)
    if naviera_filtro:
        qs = qs.filter(naviera_id=naviera_filtro)
    if q:
        qs = qs.filter(
            models.Q(contenedor__icontains=q) |
            models.Q(referencia__num_refe__icontains=q) |
            models.Q(folio__icontains=q) |
            models.Q(bl__icontains=q)
        )

    columnas = [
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

    context = {
        'prealtas': qs,
        'columnas': columnas,
        'navieras': Naviera.objects.filter(activo=True),
        'patios': Patio.objects.filter(activo=True),
        'estado_filtro': estado_filtro,
        'naviera_filtro': naviera_filtro,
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
    }
    return render(request, 'vacios/detalle.html', context)


@login_required
def vacios_dashboard_metricas_view(request):
    metricas = calcular_metricas_vacios()
    context = {
        'metricas': metricas,
    }
    return render(request, 'vacios/dashboard_metricas.html', context)
