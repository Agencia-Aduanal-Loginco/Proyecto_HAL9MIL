from django.core.management.base import BaseCommand
from vacios.models import PreAltaVacio, ESTADOS_TERMINALES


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
            self.stdout.write('Reglas con FALLA / ADVERTENCIA:')
            conteo = {}
            activas = PreAltaVacio.objects.exclude(estado__in=ESTADOS_TERMINALES).only('verificacion_bl')
            for p in activas.iterator():
                for r in (p.verificacion_bl or {}).get('reglas', []):
                    if r.get('estado') in ('FALLA', 'ADVERTENCIA'):
                        clave = (r.get('codigo'), r.get('estado'))
                        conteo[clave] = conteo.get(clave, 0) + 1
            for (codigo, estado), n in sorted(conteo.items(), key=lambda x: (int(x[0][0][1:]), x[0][1])):
                self.stdout.write(f'  {codigo} {estado}: {n}')
            return

        from vacios.jobs import vacios_verificar_bl
        count = vacios_verificar_bl()
        self.stdout.write(self.style.SUCCESS(f'Verificación B/L completada para {count} pre-altas.'))
