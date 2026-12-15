from django.core.management.base import BaseCommand
from django.utils import timezone
from datetime import timedelta
from vacios.models import PreAltaVacio, ESTADOS_TERMINALES
from vacios.services_verificacion_bl import verificar_bl


class Command(BaseCommand):
    help = 'Ejecuta verificación de B/L para pre-altas pendientes o con más de 24h.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--resumen',
            action='store_true',
            help='Muestra resumen de cuántas pre-altas hay por resultado de verificación y regla.',
        )

    def handle(self, *args, **options):
        if options['resumen']:
            self.stdout.write('--- Resumen de Verificación de B/L ---')
            total = PreAltaVacio.objects.exclude(estado__in=ESTADOS_TERMINALES).count()
            self.stdout.write(f'Total pre-altas activas: {total}')
            for estado, _ in PreAltaVacio.ESTADOS_VERIFICACION_BL:
                count = PreAltaVacio.objects.exclude(estado__in=ESTADOS_TERMINALES).filter(verificacion_bl_estado=estado).count()
                self.stdout.write(f'  {estado}: {count}')
            return

        hace_24h = timezone.now() - timedelta(hours=24)
        prealtas = (
            PreAltaVacio.objects
            .exclude(estado__in=ESTADOS_TERMINALES)
            .filter(
                verificacion_bl_estado__in=['PENDIENTE', 'BL_EN_PROCESO', 'SIN_BL']
            ) | PreAltaVacio.objects.exclude(estado__in=ESTADOS_TERMINALES).filter(
                verificacion_bl_en__lt=hace_24h
            )
        ).distinct()

        count = 0
        for p in prealtas:
            verificar_bl(p, fuente='management_command')
            count += 1
        self.stdout.write(self.style.SUCCESS(f'Verificación B/L completada para {count} pre-altas.'))
