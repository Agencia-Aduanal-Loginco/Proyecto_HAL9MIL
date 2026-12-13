"""
Métricas de vacíos calculadas con datos reales de la base. Cuando un dato
no se puede calcular todavía, se devuelve None y la plantilla muestra
"Sin datos" en lugar de un número inventado.
"""
from django.utils import timezone

from .jobs import FUENTE_JOB
from .models import ESTADOS_TERMINALES, PreAltaEvento, PreAltaVacio


def _pct(parte, total):
    return round(parte * 100.0 / total, 1) if total else None


def calcular_metricas_vacios(hoy=None) -> dict:
    hoy = hoy or timezone.localdate()
    qs = PreAltaVacio.objects.all()
    activas = qs.exclude(estado__in=ESTADOS_TERMINALES)
    total = qs.count()

    # Detectadas por el job vs. capturadas a mano: fuente del primer evento.
    automaticas = PreAltaEvento.objects.filter(
        estado_anterior='', fuente=FUENTE_JOB
    ).values('pre_alta').distinct().count()

    # Cumplimiento de días libres: entregas (evento ENTREGADA) en o antes de la fecha límite.
    entregas = (
        PreAltaEvento.objects.filter(estado_nuevo='ENTREGADA', pre_alta__fecha_limite__isnull=False)
        .select_related('pre_alta')
    )
    con_fecha = 0
    a_tiempo = 0
    for ev in entregas:
        con_fecha += 1
        if timezone.localtime(ev.creado_en).date() <= ev.pre_alta.fecha_limite:
            a_tiempo += 1

    return {
        'total': total,
        'activas': activas.count(),
        'en_revision': activas.filter(requiere_revision=True).count(),
        'vencidas_activas': activas.filter(fecha_limite__lt=hoy).count(),
        'cerradas': qs.filter(estado='CERRADA').count(),
        'automaticas_pct': _pct(automaticas, total),
        'entregas_evaluadas': con_fecha,
        'cumplimiento_dias_libres_pct': _pct(a_tiempo, con_fecha),
    }
