import os
import sys

from django.apps import AppConfig


class DrawsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "draws"
    verbose_name = "Items & Draws"

    def ready(self):
        from django.conf import settings

        from . import background

        if background.should_start(sys.argv, os.environ, settings.RUN_SETTLER_WITH_SERVER):
            background.start(settings.SETTLER_INTERVAL)
