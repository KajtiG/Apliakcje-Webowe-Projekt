"""Monitoring logowań i sesji (zdarzenia trafiają do loggera kino.security -> Log Analytics)."""
import logging
import time

from django.contrib.auth.signals import user_logged_in, user_logged_out, user_login_failed
from django.dispatch import receiver

from .models import UserSession
from .utils import client_ip

security_log = logging.getLogger("kino.security")


@receiver(user_logged_in)
def on_login(sender, request, user, **kwargs):
    if request is None:
        return
    session = request.session
    if not session.session_key:          # po flush() klucz powstaje dopiero przy zapisie
        session.save()
    now = time.time()
    session["started_at"] = now          # początek limitu absolutnego
    session["rotated_at"] = now
    ip = client_ip(request) or None
    UserSession.objects.update_or_create(
        session_key=session.session_key,
        defaults={"user": user, "ip": ip, "user_agent": request.META.get("HTTP_USER_AGENT", "")[:255]},
    )
    security_log.info("session started user=%r ip=%s", user.get_username(), ip)


@receiver(user_logged_out)
def on_logout(sender, request, user, **kwargs):
    if request is not None and request.session.session_key:
        UserSession.objects.filter(session_key=request.session.session_key).delete()
    security_log.info("session ended user=%r", getattr(user, "get_username", lambda: "?")())


@receiver(user_login_failed)
def on_login_failed(sender, credentials, request=None, **kwargs):
    ip = client_ip(request) if request is not None else "?"
    security_log.warning("login failed user=%r ip=%s", (credentials or {}).get("username"), ip)
