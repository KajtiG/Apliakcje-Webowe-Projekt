from datetime import timedelta

from django.contrib.sessions.models import Session
from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.utils import timezone

from kino.models import ThrottleHit, UserSession


class Command(BaseCommand):
    help = ("Sprzątanie: wygasłe sesje Django, osierocone wpisy monitoringu sesji i stare wpisy limitów. "
            "Uruchamiaj cyklicznie (np. raz na dobę, job w Container Apps).")

    def handle(self, *args, **opts):
        call_command("clearsessions")
        alive = Session.objects.filter(expire_date__gt=timezone.now()).values("session_key")
        orphans, _ = UserSession.objects.exclude(session_key__in=alive).delete()
        old, _ = ThrottleHit.objects.filter(created_at__lt=timezone.now() - timedelta(days=1)).delete()
        self.stdout.write(self.style.SUCCESS(
            f"Usunięto osieroconych wpisów sesji: {orphans}, starych wpisów limitów: {old}."))
