"""Reset i zmiana hasła: krótko ważny token, limity prób, powiadomienia, kończenie starych sesji."""
import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import views as auth_views
from django.core.mail import send_mail
from django.urls import reverse_lazy

from .models import UserSession
from .utils import client_ip, end_other_sessions, throttle_allow

security_log = logging.getLogger("kino.security")


class ThrottledPasswordResetView(auth_views.PasswordResetView):
    template_name = "registration/password_reset_form.html"
    email_template_name = "registration/password_reset_email.html"
    subject_template_name = "registration/password_reset_subject.txt"
    success_url = reverse_lazy("password_reset_done")

    @property
    def extra_email_context(self):
        return {"valid_minutes": settings.PASSWORD_RESET_TIMEOUT // 60}

    def post(self, request, *args, **kwargs):
        ip = client_ip(request)
        email = request.POST.get("email", "").strip().lower()
        # Limit liczy każde żądanie niezależnie od tego, czy konto istnieje (brak wycieku informacji)
        if not (throttle_allow("reset-ip", ip, 10, 3600) and throttle_allow("reset-email", email, 3, 3600)):
            security_log.warning("password reset throttled ip=%s", ip)
            messages.error(request, "Zbyt wiele próśb o reset hasła. Spróbuj ponownie za godzinę.")
            return self.render_to_response(self.get_context_data(form=self.get_form()), status=429)
        security_log.info("password reset requested ip=%s", ip)
        return super().post(request, *args, **kwargs)


class LoggedPasswordResetConfirmView(auth_views.PasswordResetConfirmView):
    template_name = "registration/password_reset_confirm.html"
    success_url = reverse_lazy("password_reset_complete")

    def form_valid(self, form):
        user = form.user
        response = super().form_valid(form)
        ended = end_other_sessions(user)           # po resecie hasła wylogowujemy wszystkie urządzenia
        security_log.info("password reset completed user=%r ip=%s sessions_ended=%s",
                          user.get_username(), client_ip(self.request), ended)
        if user.email:
            try:
                send_mail(
                    "Twoje hasło zostało zmienione",
                    "Hasło do Twojego konta w kinie zostało właśnie zmienione. "
                    "Jeśli to nie Ty, skontaktuj się z obsługą kina.",
                    None, [user.email],
                )
            except Exception:
                security_log.exception("could not send password-changed notice user=%r", user.get_username())
        return response


class SessionAwarePasswordChangeView(auth_views.PasswordChangeView):
    template_name = "registration/password_change_form.html"
    success_url = reverse_lazy("password_change_done")

    def form_valid(self, form):
        old_key = self.request.session.session_key
        response = super().form_valid(form)        # update_session_auth_hash zmienia token sesji
        new_key = self.request.session.session_key
        UserSession.objects.filter(session_key=old_key).update(session_key=new_key)
        ended = end_other_sessions(self.request.user, keep_key=new_key)
        security_log.info("password changed user=%r ip=%s sessions_ended=%s",
                          self.request.user.get_username(), client_ip(self.request), ended)
        return response
