from django.apps import AppConfig


class VaciosConfig(AppConfig):
    name = 'vacios'

    def ready(self):
        import vacios.receivers  # noqa
