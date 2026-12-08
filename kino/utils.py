"""Funkcje pomocnicze współdzielone przez widoki, middleware, axes i throttling."""
import hashlib
import ipaddress
from datetime import timedelta

from django.conf import settings
from django.contrib.sessions.models import Session
from django.utils import timezone


def client_ip(request, *args, **kwargs):
    """Adres IP klienta.

    Za Application Gateway (DJANGO_BEHIND_PROXY=1) bierzemy ostatni wpis X-Forwarded-For
    (dopisuje go zaufane proxy; wcześniejsze wpisy może podrobić klient). Bez proxy używamy
    REMOTE_ADDR, więc nagłówek podsyłany przez klienta nie wpływa na blokady ani logi.
    Wynik jest walidowany jako adres IP.
    """
    remote = request.META.get("REMOTE_ADDR", "")
    if getattr(settings, "BEHIND_PROXY", False):
        xff = request.META.get("HTTP_X_FORWARDED_FOR", "")
        if xff:
            candidate = xff.split(",")[-1].strip()
            if candidate.startswith("["):                 # [IPv6]:port
                candidate = candidate[1:].split("]")[0]
            elif candidate.count(":") == 1:               # IPv4:port (App Gateway dopisuje port)
                candidate = candidate.rsplit(":", 1)[0]
            try:
                return str(ipaddress.ip_address(candidate))
            except ValueError:
                pass
    return remote


def throttle_allow(scope, key, limit, window_seconds):
    """True, jeśli zdarzenie mieści się w limicie (limit na okno czasowe); zapisuje je."""
    from .models import ThrottleHit
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:48]
    since = timezone.now() - timedelta(seconds=window_seconds)
    recent = ThrottleHit.objects.filter(scope=scope, key=digest, created_at__gte=since).count()
    if recent >= limit:
        return False
    ThrottleHit.objects.create(scope=scope, key=digest)
    return True


def end_other_sessions(user, keep_key=None):
    """Kończy sesje użytkownika (poza keep_key). Zwraca liczbę zakończonych sesji."""
    from .models import UserSession
    qs = UserSession.objects.filter(user=user)
    if keep_key:
        qs = qs.exclude(session_key=keep_key)
    keys = list(qs.values_list("session_key", flat=True))
    Session.objects.filter(session_key__in=keys).delete()
    qs.delete()
    return len(keys)
