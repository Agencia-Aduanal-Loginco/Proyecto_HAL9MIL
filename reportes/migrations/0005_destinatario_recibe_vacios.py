from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('reportes', '0004_historialreporte_unique_exitoso'),
    ]

    operations = [
        migrations.AddField(
            model_name='destinatario',
            name='recibe_vacios_diario',
            field=models.BooleanField(default=False, verbose_name='Vacíos diario'),
        ),
        migrations.AddField(
            model_name='destinatario',
            name='recibe_vacios_semanal',
            field=models.BooleanField(default=False, verbose_name='Vacíos semanal'),
        ),
        migrations.AddField(
            model_name='destinatario',
            name='recibe_vacios_mensual',
            field=models.BooleanField(default=False, verbose_name='Vacíos mensual'),
        ),
    ]
