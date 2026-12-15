import logging
import os

from apscheduler.schedulers.background import BackgroundScheduler
from django_apscheduler.jobstores import DjangoJobStore

logger = logging.getLogger(__name__)


_SKIP_COMMANDS = {
    'migrate', 'makemigrations', 'collectstatic', 'shell',
    'test', 'createsuperuser', 'check', 'showmigrations',
    'dbshell', 'dumpdata', 'loaddata',
}


def start():
    import sys
    # Saltar en comandos de gestión que no necesitan el scheduler
    if len(sys.argv) > 1 and sys.argv[1] in _SKIP_COMMANDS:
        return
    # Evitar doble arranque en el auto-reloader de Django (desarrollo)
    if os.environ.get('RUN_MAIN') == 'true':
        return
    # Permitir deshabilitar el scheduler vía variable de entorno (para componentes worker dedicados)
    if os.environ.get('ENABLE_SCHEDULER', 'true').lower() in ('false', '0', 'no'):
        return

    from .jobs import enviar_reporte_semanal, enviar_reporte_mensual
    from finanzas.comisiones import calcular_comisiones_mes_actual
    from finanzas.jobs import ejecutar_cobranza_automatica

    scheduler = BackgroundScheduler(timezone='America/Mexico_City')
    scheduler.add_jobstore(DjangoJobStore(), 'default')

    scheduler.add_job(
        enviar_reporte_semanal,
        trigger='cron',
        day_of_week='mon',
        hour=7,
        minute=0,
        id='reporte_semanal',
        replace_existing=True,
        jobstore='default',
    )

    scheduler.add_job(
        enviar_reporte_mensual,
        trigger='cron',
        day=1,
        hour=7,
        minute=0,
        id='reporte_mensual',
        replace_existing=True,
        jobstore='default',
    )

    scheduler.add_job(
        calcular_comisiones_mes_actual,
        trigger='cron',
        day=1,
        hour=6,
        minute=0,
        id='calcular_comisiones',
        replace_existing=True,
        jobstore='default',
    )

    scheduler.add_job(
        ejecutar_cobranza_automatica,
        trigger='cron',
        hour=8,
        minute=0,
        id='cobranza_automatica',
        replace_existing=True,
        jobstore='default',
    )

    from glosa.jobs import reprocesar_documentos_atorados
    scheduler.add_job(
        reprocesar_documentos_atorados,
        trigger='interval',
        minutes=5,
        id='glosa_reprocesar_atorados',
        replace_existing=True,
        jobstore='default',
    )

    from vacios.jobs import (
        vacios_detectar_sin_aviso, vacios_alertas_vencimiento, vacios_resumen_diario,
        vacios_reconciliar_gateway, vacios_reporte_semanal, vacios_reporte_mensual,
        vacios_verificar_bl,
    )
    scheduler.add_job(
        vacios_detectar_sin_aviso,
        trigger='cron',
        minute=5,
        id='vacios_detectar_sin_aviso',
        replace_existing=True,
        jobstore='default',
    )
    scheduler.add_job(
        vacios_alertas_vencimiento,
        trigger='cron',
        hour='8,14',
        minute=30,
        id='vacios_alertas_vencimiento',
        replace_existing=True,
        jobstore='default',
    )
    scheduler.add_job(
        vacios_resumen_diario,
        trigger='cron',
        hour=7,
        minute=30,
        id='vacios_resumen_diario',
        replace_existing=True,
        jobstore='default',
    )
    scheduler.add_job(
        vacios_verificar_bl,
        trigger='cron',
        minute=20,
        id='vacios_verificar_bl',
        replace_existing=True,
        jobstore='default',
    )
    scheduler.add_job(
        vacios_reporte_semanal,
        trigger='cron',
        day_of_week='mon',
        hour=7,
        minute=15,
        id='vacios_reporte_semanal',
        replace_existing=True,
        jobstore='default',
    )
    scheduler.add_job(
        vacios_reporte_mensual,
        trigger='cron',
        day=1,
        hour=7,
        minute=15,
        id='vacios_reporte_mensual',
        replace_existing=True,
        jobstore='default',
    )
    scheduler.add_job(
        vacios_reconciliar_gateway,
        trigger='interval',
        minutes=30,
        id='vacios_reconciliar_gateway',
        replace_existing=True,
        jobstore='default',
    )

    try:
        scheduler.start()
        logger.info('APScheduler iniciado: semanal (lun 7am) + mensual (día 1, 7am) + comisiones (día 1, 6am) + cobranza (diario 8am) + glosa IA atorados (cada 5 min) + vacíos: sin aviso (cada hora), alertas (8:30 y 14:30), resumen (7:30), verificación B/L (cada hora, min 20), reporte semanal (lun 7:15), reporte mensual (día 1, 7:15), conciliación Loginco (cada 30 min).')
    except Exception as e:
        logger.error(f'Error al iniciar APScheduler: {e}')
