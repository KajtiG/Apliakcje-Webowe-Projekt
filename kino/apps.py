from django.apps import AppConfig
from django.db.models.signals import post_migrate

EMPLOYEE_GROUP = "Pracownik kina"

# Uprawnienia pracownika kina: filmy, seanse, sale (pełne) oraz komentarze i rezerwacje (podgląd + usuwanie).
# Brak uprawnień auth.* (użytkownicy, grupy), więc konta zarządza wyłącznie administrator.
EMPLOYEE_PERMS = (
    [f"{action}_{model}" for model in ("movie", "screening", "hall")
     for action in ("add", "change", "delete", "view")]
    + ["view_comment", "delete_comment", "view_reservation", "delete_reservation"]
)


def ensure_employee_group(sender, **kwargs):
    """Po każdym `migrate` ustawia grupę pracownika zgodnie z EMPLOYEE_PERMS (źródło prawdy: kod)."""
    from django.contrib.auth.models import Group, Permission
    group, _ = Group.objects.get_or_create(name=EMPLOYEE_GROUP)
    perms = Permission.objects.filter(content_type__app_label="kino", codename__in=EMPLOYEE_PERMS)
    group.permissions.set(perms)


class KinoConfig(AppConfig):
    name = 'kino'

    def ready(self):
        post_migrate.connect(ensure_employee_group, sender=self)
        from . import signals  # noqa: F401  (rejestracja sygnałów logowania/sesji)
