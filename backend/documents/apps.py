from django.apps import AppConfig


class DocumentsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "documents"
    verbose_name = "Documents"

    def ready(self):
        # Branche les side-effects (journal d'audit + notifications) sur le
        # signal `post_transition` de django-fsm.
        #
        # IMPORTANT : le receiver est importé DANS `ready()` ; la fonction qui
        # le connecte doit donc être conservée en module (sinon le module est
        # ramassé par le GC et Django supprime le receiver « faible »).
        from . import signals  # noqa: F401
