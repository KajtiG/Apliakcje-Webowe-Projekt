import logging
import time

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout
from django.shortcuts import redirect
from django.utils import timezone
from django.utils.cache import add_never_cache_headers

from .models import UserSession
from .utils import client_ip

security_log = logging.getLogger("kino.security")

ACTIVITY_TOUCH_SECONDS = 60   # jak często zapisujemy "ostatnią aktywność" (żeby nie pisać do bazy co żądanie)


class SessionSecurityMiddleware:
    """Limit absolutny sesji, okresowa zmiana tokenu sesji i monitoring aktywności.

    Wygaśnięcie po bezczynności załatwia Django (SESSION_COOKIE_AGE + SESSION_SAVE_EVERY_REQUEST).
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated:
            session = request.session
            now = time.time()
            started = session.setdefault("started_at", now)   # sesje sprzed wdrożenia też dostają limit

            if now - started > settings.SESSION_ABSOLUTE_TIMEOUT:
                security_log.info("session expired (absolute limit) user=%r ip=%s",
                                  request.user.get_username(), client_ip(request))
                UserSession.objects.filter(session_key=session.session_key).delete()
                logout(request)
                messages.info(request, "Sesja wygasła. Zaloguj się ponownie.")
                return redirect("login")

            if now - session.get("rotated_at", started) > settings.SESSION_ROTATE_EVERY:
                old_key = session.session_key
                session.cycle_key()                            # nowy token sesji, te same dane
                UserSession.objects.filter(session_key=old_key).update(session_key=session.session_key)
                session["rotated_at"] = now
                security_log.info("session token rotated user=%r", request.user.get_username())

            if now - session.get("touched_at", 0) > ACTIVITY_TOUCH_SECONDS:
                session["touched_at"] = now
                updated = UserSession.objects.filter(session_key=session.session_key).update(
                    last_activity=timezone.now())
                if not updated and session.session_key:        # sesja sprzed wdrożenia monitoringu
                    UserSession.objects.update_or_create(
                        session_key=session.session_key,
                        defaults={"user": request.user, "ip": client_ip(request) or None,
                                  "user_agent": request.META.get("HTTP_USER_AGENT", "")[:255]},
                    )
        return self.get_response(request)


class SecurityHeadersMiddleware:
    """Nagłówki, których Django nie ustawia samo."""

    PERMISSIONS_POLICY = "camera=(), microphone=(), geolocation=(), payment=(), usb=(), interest-cohort=()"

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        response.headers.setdefault("Permissions-Policy", self.PERMISSIONS_POLICY)
        # Strony dynamiczne (dane użytkownika, tokeny CSRF w formularzach) nie mogą zostać w cache
        # przeglądarki ani serwerów pośredniczących (np. przycisk "wstecz" po wylogowaniu).
        # Odpowiedzi z własnym Cache-Control (np. obrazki komentarzy) zostają bez zmian,
        # a pliki statyczne obsługuje WhiteNoise przed tym middleware (z własnym cache).
        if "Cache-Control" not in response.headers:
            add_never_cache_headers(response)
        return response
