from django.db import migrations


def crear_grupo_vacios(apps, schema_editor):
    Group = apps.get_model('auth', 'Group')
    Group.objects.get_or_create(name='Vacios')


def def_revert(apps, schema_editor):
    Group = apps.get_model('auth', 'Group')
    Group.objects.filter(name='Vacios').delete()


class Migration(migrations.Migration):

    dependencies = [
        ('vacios', '0001_initial'),
    ]

    operations = [
        migrations.RunPython(crear_grupo_vacios, def_revert),
    ]
