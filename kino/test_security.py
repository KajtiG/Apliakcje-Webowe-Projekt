"""Testy wymagań bezpieczeństwa: rola pracownika, sesje, ciasteczka, reset hasła, walidacja, nagłówki."""
import io
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.contrib.auth.models import Group, User
from django.contrib.auth.tokens import PasswordResetTokenGenerator, default_token_generator
from django.contrib.sessions.models import Session
from django.core import mail
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from PIL import Image

from kino.apps import EMPLOYEE_GROUP
from kino.models import Comment, Hall, Movie, Rating, Reservation, Screening, ThrottleHit, UserSession
from kino.test_app import PASSWORD, TEST_STORAGES
from kino.utils import client_ip, throttle_allow

NEW_PASSWORD = PASSWORD + "-nowe"


def png_bytes(size=(20, 20), fmt="PNG", exif=None):
    buf = io.BytesIO()
    kwargs = {"exif": exif} if exif else {}
    Image.new("RGB", size, (200, 30, 30)).save(buf, format=fmt, **kwargs)
    return buf.getvalue()


@override_settings(STORAGES=TEST_STORAGES)
class SecBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.movie = Movie.objects.create(title="Matrix", description="Opis", year=1999, duration=136)
        cls.hall = Hall.objects.create(name="Sala 1", seat_rows=5, seat_cols=5)
        cls.screening = Screening.objects.create(
            movie=cls.movie, starts_at=timezone.now() + timedelta(days=2), hall=cls.hall)
        cls.anna = User.objects.create_user("anna", "anna@example.com", PASSWORD)
        cls.bob = User.objects.create_user("bob", "bob@example.com", PASSWORD)
        cls.admin = User.objects.create_superuser("szef", "szef@example.com", PASSWORD)
        cls.employee = User.objects.create_user("pracownik", "p@example.com", PASSWORD, is_staff=True)
        cls.employee.groups.add(Group.objects.get(name=EMPLOYEE_GROUP))

    def login_client(self, username="anna", password=PASSWORD, **extra):
        from django.test import Client
        c = Client()
        r = c.post("/accounts/login/", {"username": username, "password": password}, **extra)
        self.assertEqual(r.status_code, 302, "logowanie powinno się udać")
        return c


# --------------------------------------------------------------------------- 1. Pracownik kina
class EmployeeRoleTests(SecBase):
    def test_grupa_pracownika_istnieje_z_wlasciwymi_uprawnieniami(self):
        perms = set(Group.objects.get(name=EMPLOYEE_GROUP).permissions.values_list("codename", flat=True))
        for model in ("movie", "screening", "hall"):
            for action in ("add", "change", "delete", "view"):
                self.assertIn(f"{action}_{model}", perms)
        self.assertIn("delete_comment", perms)
        self.assertLessEqual({"view_reservation", "delete_reservation"}, perms)
        self.assertFalse({"add_reservation", "change_reservation"} & perms)
        self.assertFalse({p for p in perms if p.endswith("_user") or p.endswith("_group")})

    def test_pracownik_nie_jest_administratorem(self):
        self.assertTrue(self.employee.is_staff)
        self.assertFalse(self.employee.is_superuser)

    def test_pracownik_zarzadza_filmami_seansami_i_salami(self):
        c = self.login_client("pracownik")
        r = c.post("/admin/kino/hall/add/", {"name": "Sala VIP", "seat_rows": 4, "seat_cols": 6})
        self.assertEqual(r.status_code, 302)
        hall = Hall.objects.get(name="Sala VIP")
        self.assertEqual((hall.seat_rows, hall.seat_cols), (4, 6))

        r = c.post("/admin/kino/movie/add/", {"title": "Nowy film", "description": "x", "year": 2020, "duration": 100})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(Movie.objects.filter(title="Nowy film").exists())

        r = c.post("/admin/kino/screening/add/", {
            "movie": self.movie.id, "hall": hall.id,
            "starts_at_0": "2031-01-01", "starts_at_1": "18:00:00"})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(Screening.objects.filter(hall=hall).exists())

    def test_pracownik_nie_zarzadza_kontami(self):
        c = self.login_client("pracownik")
        for url in ("/admin/auth/user/", "/admin/auth/user/add/", f"/admin/auth/user/{self.anna.id}/change/",
                    "/admin/auth/group/", "/admin/auth/group/add/", "/admin/kino/usersession/",
                    "/admin/axes/accessattempt/"):
            self.assertEqual(c.get(url).status_code, 403, url)
        # nie da się nadać sobie praw przez POST
        r = c.post(f"/admin/auth/user/{self.employee.id}/change/", {"is_superuser": "on", "username": "pracownik"})
        self.assertEqual(r.status_code, 403)
        self.employee.refresh_from_db()
        self.assertFalse(self.employee.is_superuser)

    def test_administrator_zarzadza_kontami(self):
        c = self.login_client("szef")
        self.assertEqual(c.get("/admin/auth/user/").status_code, 200)
        self.assertEqual(c.get("/admin/kino/usersession/").status_code, 200)

    def test_pracownik_usuwa_dowolny_komentarz_na_stronie(self):
        comment = Comment.objects.create(movie=self.movie, user=self.anna, body="x")
        c = self.login_client("pracownik")
        r = c.post(f"/comment/{comment.id}/delete/")
        self.assertEqual(r.status_code, 302)
        self.assertFalse(Comment.objects.filter(id=comment.id).exists())

    def test_pracownik_usuwa_komentarz_w_panelu_ale_nie_edytuje_ani_nie_dodaje(self):
        comment = Comment.objects.create(movie=self.movie, user=self.anna, body="x")
        c = self.login_client("pracownik")
        self.assertEqual(c.get("/admin/kino/comment/").status_code, 200)
        self.assertEqual(c.get("/admin/kino/comment/add/").status_code, 403)
        r = c.post(f"/admin/kino/comment/{comment.id}/change/", {"body": "zmienione"})
        self.assertIn(r.status_code, (302, 403))
        comment.refresh_from_db()
        self.assertEqual(comment.body, "x")
        r = c.post(f"/admin/kino/comment/{comment.id}/delete/", {"post": "yes"})
        self.assertEqual(r.status_code, 302)
        self.assertFalse(Comment.objects.filter(id=comment.id).exists())

    def test_pracownik_widzi_i_usuwa_bilety_wszystkich_ale_nie_dodaje_ani_nie_zmienia(self):
        res = Reservation.objects.create(user=self.anna, screening=self.screening, seat_row=1, seat_col=1)
        c = self.login_client("pracownik")
        lista = c.get("/admin/kino/reservation/")
        self.assertEqual(lista.status_code, 200)
        self.assertContains(lista, "anna")
        self.assertEqual(c.get(f"/admin/kino/reservation/{res.id}/change/").status_code, 200)
        self.assertEqual(c.get("/admin/kino/reservation/add/").status_code, 403)
        r = c.post("/admin/kino/reservation/add/", {
            "user": self.bob.id, "screening": self.screening.id, "seat_row": 2, "seat_col": 2})
        self.assertEqual(r.status_code, 403)
        self.assertFalse(Reservation.objects.filter(user=self.bob).exists())
        r = c.post(f"/admin/kino/reservation/{res.id}/change/", {
            "user": self.bob.id, "screening": self.screening.id, "seat_row": 3, "seat_col": 3})
        self.assertEqual(r.status_code, 403)
        res.refresh_from_db()
        self.assertEqual((res.user, res.seat_row, res.seat_col), (self.anna, 1, 1))
        r = c.post(f"/admin/kino/reservation/{res.id}/delete/", {"post": "yes"})
        self.assertEqual(r.status_code, 302)
        self.assertFalse(Reservation.objects.filter(id=res.id).exists())

    def test_zwykly_uzytkownik_i_staff_bez_uprawnien_nie_usuna_cudzego_komentarza(self):
        comment = Comment.objects.create(movie=self.movie, user=self.anna, body="x")
        staff_bez_praw = User.objects.create_user("goly_staff", "g@example.com", PASSWORD, is_staff=True)
        for name in ("bob", "goly_staff"):
            c = self.login_client(name)
            c.post(f"/comment/{comment.id}/delete/")
            self.assertTrue(Comment.objects.filter(id=comment.id).exists(), name)

    def test_przycisk_usuwania_widoczny_dla_pracownika_ale_nie_dla_zwyklego_uzytkownika(self):
        Comment.objects.create(movie=self.movie, user=self.anna, body="cudzy komentarz")
        emp = self.login_client("pracownik").get(f"/movie/{self.movie.id}/")
        self.assertContains(emp, "Usuń komentarz")
        bob = self.login_client("bob").get(f"/movie/{self.movie.id}/")
        self.assertNotContains(bob, "Usuń komentarz")

    def test_nie_mozna_zmniejszyc_sali_ponizej_zajetych_miejsc(self):
        Reservation.objects.create(user=self.anna, screening=self.screening, seat_row=5, seat_col=5)
        c = self.login_client("pracownik")
        r = c.post(f"/admin/kino/hall/{self.hall.id}/change/", {"name": "Sala 1", "seat_rows": 3, "seat_cols": 3})
        self.assertEqual(r.status_code, 200)            # formularz z błędem, bez zapisu
        self.assertContains(r, "Nie można zmniejszyć sali")
        self.hall.refresh_from_db()
        self.assertEqual((self.hall.seat_rows, self.hall.seat_cols), (5, 5))

    def test_nie_mozna_usunac_sali_z_seansami(self):
        c = self.login_client("pracownik")
        c.post(f"/admin/kino/hall/{self.hall.id}/delete/", {"post": "yes"})
        self.assertTrue(Hall.objects.filter(id=self.hall.id).exists())

    def test_komenda_create_employee(self):
        call_command("create_employee", username="nowy_prac", email="n@example.com", password=PASSWORD, verbosity=0)
        u = User.objects.get(username="nowy_prac")
        self.assertTrue(u.is_staff)
        self.assertFalse(u.is_superuser)
        self.assertTrue(u.groups.filter(name=EMPLOYEE_GROUP).exists())
        self.assertTrue(u.has_perm("kino.add_hall"))
        self.assertFalse(u.has_perm("auth.change_user"))

    def test_komenda_create_employee_odrzuca_slabe_haslo_i_duplikat(self):
        with self.assertRaises(CommandError):
            call_command("create_employee", username="x_prac", email="x@example.com", password="123", verbosity=0)
        with self.assertRaises(CommandError):
            call_command("create_employee", username="ANNA", email="a2@example.com", password=PASSWORD, verbosity=0)


# --------------------------------------------------------------------------- 2. Sesje i ciasteczka
class CookieTests(SecBase):
    @override_settings(SESSION_COOKIE_SECURE=True, CSRF_COOKIE_SECURE=True,
                       SESSION_COOKIE_NAME="__Host-sessionid", CSRF_COOKIE_NAME="__Host-csrftoken")
    def test_ciasteczka_maja_flagi_secure_httponly_samesite(self):
        r = self.client.get("/accounts/login/")
        csrf = r.cookies["__Host-csrftoken"]
        self.assertTrue(csrf["secure"])
        self.assertTrue(csrf["httponly"])
        self.assertEqual(csrf["samesite"], "Lax")
        r = self.client.post("/accounts/login/", {"username": "anna", "password": PASSWORD})
        sess = r.cookies["__Host-sessionid"]
        self.assertTrue(sess["secure"])
        self.assertTrue(sess["httponly"])
        self.assertEqual(sess["samesite"], "Lax")
        self.assertEqual(sess["path"], "/")
        self.assertFalse(sess["domain"])               # wymóg prefiksu __Host-
        self.assertFalse(sess["max-age"])              # wygasa też po zamknięciu przeglądarki

    def test_konfiguracja_ciasteczek(self):
        self.assertTrue(settings.SESSION_COOKIE_HTTPONLY)
        self.assertTrue(settings.CSRF_COOKIE_HTTPONLY)
        self.assertTrue(settings.SESSION_EXPIRE_AT_BROWSER_CLOSE)
        self.assertEqual(settings.SESSION_COOKIE_AGE, 15 * 60)
        self.assertTrue(settings.SESSION_SAVE_EVERY_REQUEST)


class SessionTests(SecBase):
    def test_wygasniecie_po_bezczynnosci_jest_ustawione_na_15_minut(self):
        c = self.login_client()
        session = Session.objects.get(session_key=c.session.session_key)
        remaining = (session.expire_date - timezone.now()).total_seconds()
        self.assertLessEqual(remaining, 15 * 60)
        self.assertGreater(remaining, 14 * 60)

    def test_logowanie_zmienia_token_sesji(self):
        pre = self.client.session
        pre["cokolwiek"] = 1
        pre.save()
        key_before = self.client.session.session_key
        self.client.post("/accounts/login/", {"username": "anna", "password": PASSWORD})
        self.assertNotEqual(self.client.session.session_key, key_before)
        self.assertFalse(Session.objects.filter(session_key=key_before).exists())   # stary token martwy

    def test_logowanie_tworzy_wpis_monitoringu_a_wylogowanie_go_usuwa(self):
        c = self.login_client(REMOTE_ADDR="10.1.2.3", HTTP_USER_AGENT="TestBrowser/1.0")
        us = UserSession.objects.get(user=self.anna)
        self.assertEqual(us.ip, "10.1.2.3")
        self.assertEqual(us.user_agent, "TestBrowser/1.0")
        self.assertEqual(us.session_key, c.session.session_key)
        c.post("/accounts/logout/")
        self.assertFalse(UserSession.objects.filter(user=self.anna).exists())

    def test_wylogowanie_tylko_metoda_post(self):
        c = self.login_client()
        self.assertEqual(c.get("/accounts/logout/").status_code, 405)
        self.assertIn("_auth_user_id", c.session)

    def test_dezaktywacja_konta_konczy_aktywna_sesje(self):
        c = self.login_client()
        self.assertEqual(c.get("/my/").status_code, 200)
        self.anna.is_active = False
        self.anna.save()
        r = c.get("/my/")
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r["Location"].startswith("/accounts/login/"))
        c.post(f"/movie/{self.movie.id}/rate/", {"stars": 5})
        self.assertFalse(Rating.objects.filter(user=self.anna).exists())

    def test_usuniecie_konta_konczy_aktywna_sesje(self):
        c = self.login_client()
        self.assertEqual(c.get("/my/").status_code, 200)
        self.anna.delete()
        r = c.get("/my/")
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r["Location"].startswith("/accounts/login/"))

    def test_limit_absolutny_sesji_wylogowuje(self):
        c = self.login_client()
        session = c.session
        session["started_at"] = time.time() - settings.SESSION_ABSOLUTE_TIMEOUT - 5
        session.save()
        r = c.get("/my/")
        self.assertEqual(r.status_code, 302)
        self.assertIn("/accounts/login/", r["Location"])
        self.assertNotIn("_auth_user_id", c.session)
        self.assertFalse(UserSession.objects.filter(user=self.anna).exists())

    def test_okresowa_zmiana_tokenu_sesji(self):
        c = self.login_client()
        old_key = c.session.session_key
        session = c.session
        session["rotated_at"] = time.time() - settings.SESSION_ROTATE_EVERY - 5
        session.save()
        r = c.get("/my/")
        self.assertEqual(r.status_code, 200)                       # nadal zalogowany
        new_key = c.session.session_key
        self.assertNotEqual(new_key, old_key)
        self.assertFalse(Session.objects.filter(session_key=old_key).exists())
        self.assertTrue(UserSession.objects.filter(session_key=new_key, user=self.anna).exists())

    def test_sesja_sprzed_wdrozenia_monitoringu_jest_dopisywana(self):
        c = self.login_client()
        UserSession.objects.all().delete()
        session = c.session
        session["touched_at"] = 0
        session.save()
        c.get("/my/")
        self.assertTrue(UserSession.objects.filter(user=self.anna).exists())

    def test_strona_moje_sesje_i_konczenie_pozostalych(self):
        a = self.login_client(HTTP_USER_AGENT="Laptop")
        b = self.login_client(HTTP_USER_AGENT="Telefon")
        page = b.get("/accounts/sessions/")
        self.assertContains(page, "Laptop")
        self.assertContains(page, "Telefon")
        r = b.post("/accounts/sessions/revoke-others/")
        self.assertEqual(r.status_code, 302)
        self.assertNotIn("_auth_user_id", a.client.session if hasattr(a, "client") else a.session)  # A wylogowany
        self.assertIn("_auth_user_id", b.session)                                                  # B zostaje

    def test_nie_mozna_zakonczyc_cudzej_sesji(self):
        a = self.login_client("anna")
        self.login_client("bob")
        bobs = UserSession.objects.get(user=self.bob)
        r = a.post(f"/accounts/sessions/{bobs.pk}/revoke/")
        self.assertEqual(r.status_code, 404)
        self.assertTrue(Session.objects.filter(session_key=bobs.session_key).exists())

    def test_zmiana_hasla_konczy_inne_sesje_i_zachowuje_biezaca(self):
        a = self.login_client()
        b = self.login_client()
        r = b.post("/accounts/password_change/", {
            "old_password": PASSWORD, "new_password1": NEW_PASSWORD, "new_password2": NEW_PASSWORD})
        self.assertEqual(r.status_code, 302)
        self.assertNotIn("_auth_user_id", a.session)
        self.assertEqual(b.get("/my/").status_code, 200)
        self.assertEqual(UserSession.objects.filter(user=self.anna).count(), 1)
        self.assertTrue(UserSession.objects.filter(session_key=b.session.session_key).exists())

    def test_purge_sessions_czysci_osierocone_wpisy(self):
        self.login_client()
        Session.objects.all().delete()
        ThrottleHit.objects.create(scope="x", key="y", created_at=timezone.now() - timedelta(days=3))
        call_command("purge_sessions", verbosity=0)
        self.assertFalse(UserSession.objects.exists())
        self.assertFalse(ThrottleHit.objects.exists())

    def test_zdarzenia_sesji_trafiaja_do_logow_bezpieczenstwa(self):
        with self.assertLogs("kino.security", level="INFO") as cm:
            self.login_client()
        self.assertTrue(any("session started" in line for line in cm.output))
        with self.assertLogs("kino.security", level="WARNING") as cm:
            self.client.post("/accounts/login/", {"username": "anna", "password": "zle"})
        self.assertTrue(any("login failed" in line for line in cm.output))


# --------------------------------------------------------------------------- 3. Reset hasła
class PasswordResetTests(SecBase):
    def link_for(self, user):
        user.refresh_from_db()      # token zależy m.in. od last_login (zmienia się przy logowaniu)
        uid = urlsafe_base64_encode(force_bytes(user.pk))
        return f"/accounts/reset/{uid}/{default_token_generator.make_token(user)}/"

    def test_timeout_tokenu_to_10_minut(self):
        self.assertEqual(settings.PASSWORD_RESET_TIMEOUT, 10 * 60)

    def test_token_wazny_do_10_minut_potem_wygasa(self):
        url = self.link_for(self.anna)
        in_9 = datetime.now() + timedelta(minutes=9)
        with mock.patch.object(PasswordResetTokenGenerator, "_now", return_value=in_9):
            self.assertEqual(self.client.get(url).status_code, 302)       # poprawny -> przekierowanie do formularza
        in_11 = datetime.now() + timedelta(minutes=11)
        with mock.patch.object(PasswordResetTokenGenerator, "_now", return_value=in_11):
            r = self.client.get(url)
            self.assertEqual(r.status_code, 200)
            self.assertContains(r, "nieważny lub wygasł")

    def test_token_jest_jednorazowy_i_reset_wylogowuje_inne_sesje(self):
        victim_session = self.login_client()          # sesja "ofiary" na innym urządzeniu
        url = self.link_for(self.anna)
        r = self.client.get(url)
        set_url = r["Location"]
        r = self.client.post(set_url, {"new_password1": NEW_PASSWORD, "new_password2": NEW_PASSWORD})
        self.assertEqual(r.status_code, 302)
        self.assertNotIn("_auth_user_id", victim_session.session)      # stara sesja zakończona
        self.assertFalse(UserSession.objects.filter(user=self.anna).exists())
        from django.test import Client
        again = Client().get(url)                                     # ten sam link drugi raz
        self.assertContains(again, "nieważny lub wygasł")
        self.assertTrue(any("zmienione" in m.subject for m in mail.outbox))   # powiadomienie o zmianie

    def test_reset_wysyla_mail_z_informacja_o_waznosci(self):
        r = self.client.post("/accounts/password_reset/", {"email": "anna@example.com"})
        self.assertRedirects(r, "/accounts/password_reset/done/")
        self.assertEqual(len(mail.outbox), 1)
        body = mail.outbox[0].body
        self.assertIn("10 minut", body)
        self.assertRegex(body, r"/accounts/reset/[\w-]+/[\w-]+/")

    def test_reset_nie_ujawnia_czy_konto_istnieje(self):
        r = self.client.post("/accounts/password_reset/", {"email": "nikt@example.com"})
        self.assertRedirects(r, "/accounts/password_reset/done/")
        self.assertEqual(len(mail.outbox), 0)

    def test_limit_prob_resetu_na_adres_email(self):
        for _ in range(3):
            self.assertEqual(self.client.post("/accounts/password_reset/", {"email": "anna@example.com"}).status_code, 302)
        r = self.client.post("/accounts/password_reset/", {"email": "anna@example.com"})
        self.assertEqual(r.status_code, 429)
        self.assertEqual(len(mail.outbox), 3)

    def test_limit_prob_resetu_na_adres_ip(self):
        for i in range(10):
            self.client.post("/accounts/password_reset/", {"email": f"x{i}@example.com"})
        self.assertEqual(self.client.post("/accounts/password_reset/", {"email": "inny@example.com"}).status_code, 429)

    def test_slabe_haslo_przy_resecie_jest_odrzucone(self):
        r = self.client.get(self.link_for(self.anna))
        r = self.client.post(r["Location"], {"new_password1": "krotkie", "new_password2": "krotkie"})
        self.assertEqual(r.status_code, 200)
        self.anna.refresh_from_db()
        self.assertTrue(self.anna.check_password(PASSWORD))


# --------------------------------------------------------------------------- 4. Walidacja danych
class RegistrationValidationTests(SecBase):
    def register(self, **over):
        data = {"username": "swiezy", "email": "swiezy@example.com", "password": PASSWORD}
        data.update(over)
        return self.client.post("/register/", data)

    def test_odrzuca_niepoprawne_dane(self):
        bad = [
            {"username": "ab"},                      # za krótki
            {"username": "a" * 151},                 # za długi
            {"username": "zły login"},               # spacja
            {"username": "<script>alert(1)</script>"},
            {"username": "ANNA"},                    # duplikat bez względu na wielkość liter
            {"email": "to-nie-email"},
            {"email": "a" * 250 + "@example.com"},   # za długi
            {"email": "ANNA@example.com"},           # duplikat e-maila
            {"password": "krotkie1!"},               # < 10 znaków
            {"password": "a" * 129},                 # > 128 znaków
            {"password": "1234567890"},              # same cyfry
            {"username": "swiezy", "password": "swiezy12345"},   # podobne do loginu
        ]
        for over in bad:
            self.register(**over)
        self.assertFalse(User.objects.filter(username__in=["swiezy", "ab", "zły login"]).exists())
        self.assertEqual(User.objects.count(), 4)      # tylko konta z setUpTestData

    def test_poprawna_rejestracja_normalizuje_email(self):
        self.register(email="Swiezy@Example.COM")
        self.assertEqual(User.objects.get(username="swiezy").email, "swiezy@example.com")

    def test_limit_rejestracji_z_jednego_ip(self):
        for i in range(10):
            self.register(username=f"u{i}", email=f"u{i}@example.com")
        self.assertEqual(self.register(username="u99", email="u99@example.com").status_code, 429)
        self.assertFalse(User.objects.filter(username="u99").exists())


class LoginTests(SecBase):
    def test_przekierowanie_next_tylko_na_wlasna_domene(self):
        evil = ["//evil.com", "/\\evil.com", "https://evil.com/x", "javascript:alert(1)", "http://evil.com"]
        for i, nxt in enumerate(evil):
            from django.test import Client
            c = Client()
            r = c.post(f"/accounts/login/?next={nxt}", {"username": "anna", "password": PASSWORD})
            self.assertEqual(r.status_code, 302, nxt)
            self.assertEqual(r["Location"], "/", nxt)
        from django.test import Client
        r = Client().post("/accounts/login/?next=/my/", {"username": "anna", "password": PASSWORD})
        self.assertEqual(r["Location"], "/my/")

    def test_blokada_po_5_nieudanych_probach_wygasa_po_5_minutach(self):
        self.assertEqual(settings.AXES_COOLOFF_TIME, timedelta(minutes=5))
        for _ in range(5):
            self.client.post("/accounts/login/", {"username": "anna", "password": "zle"})
        r = self.client.post("/accounts/login/", {"username": "anna", "password": PASSWORD})   # dobre hasło, ale blokada
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertEqual(r.status_code, 302)
        page = self.client.get(r["Location"])
        self.assertContains(page, "zablokowane")
        self.assertContains(page, "5 min")

    def test_blokada_dotyczy_pary_login_ip_wiec_obcy_nie_zablokuje_cudzego_konta(self):
        for _ in range(5):
            self.client.post("/accounts/login/", {"username": "anna", "password": "zle"}, REMOTE_ADDR="6.6.6.6")
        from django.test import Client
        r = Client().post("/accounts/login/", {"username": "anna", "password": PASSWORD}, REMOTE_ADDR="7.7.7.7")
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r["Location"], "/")            # prawowity użytkownik loguje się normalnie

    @override_settings(BEHIND_PROXY=False)
    def test_ip_klienta_nie_zalezy_od_podrobionego_naglowka_bez_proxy(self):
        req = RequestFactory().get("/", HTTP_X_FORWARDED_FOR="1.2.3.4", REMOTE_ADDR="9.9.9.9")
        self.assertEqual(client_ip(req), "9.9.9.9")

    @override_settings(BEHIND_PROXY=True)
    def test_ip_klienta_za_proxy(self):
        rf = RequestFactory()
        self.assertEqual(client_ip(rf.get("/", HTTP_X_FORWARDED_FOR="6.6.6.6, 20.1.2.3:51234")), "20.1.2.3")
        self.assertEqual(client_ip(rf.get("/", HTTP_X_FORWARDED_FOR="[2001:db8::1]:443")), "2001:db8::1")
        self.assertEqual(client_ip(rf.get("/", HTTP_X_FORWARDED_FOR="smieci", REMOTE_ADDR="10.0.0.1")), "10.0.0.1")

    def test_limit_czestotliwosci_okno_czasowe(self):
        self.assertTrue(throttle_allow("t", "k", 2, 60))
        self.assertTrue(throttle_allow("t", "k", 2, 60))
        self.assertFalse(throttle_allow("t", "k", 2, 60))
        ThrottleHit.objects.update(created_at=timezone.now() - timedelta(seconds=61))
        self.assertTrue(throttle_allow("t", "k", 2, 60))
        self.assertFalse(ThrottleHit.objects.filter(key="k").exists())   # klucz jest hashem, nie surową wartością


class InputValidationTests(SecBase):
    def test_rezerwacja_odrzuca_niepoprawne_miejsca(self):
        c = self.login_client()
        for bad in (["a-b"], ["1--2"], ["1-1-1"], ["-1-1"], ["0-1"], ["6-1"], ["1-6"], ["1"], [""], ["1-1; DROP TABLE"]):
            c.post(f"/screening/{self.screening.id}/book/", {"seats": bad})
        self.assertEqual(Reservation.objects.count(), 0)

    def test_rezerwacja_ma_limit_miejsc_i_odrzuca_calosc(self):
        big = Hall.objects.create(name="Duża", seat_rows=5, seat_cols=5)
        sc = Screening.objects.create(movie=self.movie, starts_at=timezone.now() + timedelta(days=3), hall=big)
        c = self.login_client()
        seats = [f"{r}-{col}" for r in range(1, 4) for col in range(1, 5)]       # 12 miejsc
        c.post(f"/screening/{sc.id}/book/", {"seats": seats})
        self.assertEqual(Reservation.objects.count(), 0)
        c.post(f"/screening/{sc.id}/book/", {"seats": seats[:10]})
        self.assertEqual(Reservation.objects.count(), 10)

    def test_duplikaty_miejsc_sa_scalane(self):
        c = self.login_client()
        c.post(f"/screening/{self.screening.id}/book/", {"seats": ["1-1", "1-1", "1-1"]})
        self.assertEqual(Reservation.objects.count(), 1)

    def test_metody_zmieniajace_dane_odrzucaja_get(self):
        c = self.login_client()
        res = Reservation.objects.create(user=self.anna, screening=self.screening, seat_row=1, seat_col=1)
        comment = Comment.objects.create(movie=self.movie, user=self.anna, body="x")
        for url in (f"/screening/{self.screening.id}/book/", f"/reservation/{res.id}/cancel/",
                    f"/movie/{self.movie.id}/rate/", f"/movie/{self.movie.id}/comment/",
                    f"/comment/{comment.id}/delete/", "/accounts/logout/", "/accounts/sessions/revoke-others/"):
            self.assertEqual(c.get(url).status_code, 405, url)
        self.assertTrue(Reservation.objects.filter(id=res.id).exists())
        self.assertTrue(Comment.objects.filter(id=comment.id).exists())

    def test_cudza_rezerwacja_zwraca_404(self):
        res = Reservation.objects.create(user=self.anna, screening=self.screening, seat_row=1, seat_col=1)
        self.assertEqual(self.login_client("bob").post(f"/reservation/{res.id}/cancel/").status_code, 404)

    def test_ocena_tylko_liczby_od_1_do_10(self):
        c = self.login_client()
        for bad in ("abc", "", "5.5", "-3", "11", "0", "1e3", "9" * 50):
            c.post(f"/movie/{self.movie.id}/rate/", {"stars": bad})
        self.assertFalse(Rating.objects.exists())

    def test_komentarz_z_html_jest_zapisany_jako_tekst_i_escapowany(self):
        payload = '<script>alert("xss")</script><img src=x onerror=alert(1)>'
        c = self.login_client()
        c.post(f"/movie/{self.movie.id}/comment/", {"body": payload})
        page = c.get(f"/movie/{self.movie.id}/").content.decode()
        self.assertNotIn("<script>alert", page)
        self.assertNotIn("<img src=x", page)
        self.assertIn("&lt;script&gt;", page)

    def test_walidatory_modeli(self):
        with self.assertRaises(ValidationError):
            Hall(name="x", seat_rows=0, seat_cols=5).full_clean()
        with self.assertRaises(ValidationError):
            Hall(name="x", seat_rows=31, seat_cols=5).full_clean()
        with self.assertRaises(ValidationError):
            Hall(name="x", seat_rows=5, seat_cols=41).full_clean()
        with self.assertRaises(ValidationError):
            Movie(title="x", description="y", year=1800).full_clean()
        with self.assertRaises(ValidationError):
            Movie(title="x", description="y", duration=0).full_clean()
        with self.assertRaises(ValidationError):
            Comment(movie=self.movie, user=self.anna, body="a" * 1001).full_clean()
        Hall(name="ok", seat_rows=30, seat_cols=40).full_clean()


class SqlInjectionTests(SecBase):
    PAYLOADS = ["' OR '1'='1", "'; DROP TABLE kino_movie; --", "1 UNION SELECT password FROM auth_user --", '" OR ""="']

    def test_payloady_sql_w_formularzach_nie_dzialaja(self):
        c = self.login_client()
        for p in self.PAYLOADS:
            self.client.post("/accounts/login/", {"username": p, "password": p})
            self.client.post("/register/", {"username": p, "email": p, "password": p})
            c.post(f"/movie/{self.movie.id}/comment/", {"body": p})
            c.post(f"/movie/{self.movie.id}/rate/", {"stars": p})
            c.post(f"/screening/{self.screening.id}/book/", {"seats": p})
        self.assertTrue(Movie.objects.filter(id=self.movie.id).exists())
        self.assertEqual(User.objects.count(), 4)
        self.assertEqual(Comment.objects.count(), len(self.PAYLOADS))          # zapisane dosłownie, jako tekst
        self.assertEqual(Comment.objects.filter(body="' OR '1'='1").count(), 1)

    def test_payload_w_adresie_to_404(self):
        for path in ("/movie/1 OR 1=1/", "/movie/1;DROP TABLE x/", "/screening/' OR '1/"):
            self.assertEqual(self.client.get(path).status_code, 404, path)

    def test_w_kodzie_nie_ma_surowego_sql(self):
        root = Path(settings.BASE_DIR)
        forbidden = re.compile(r"\.raw\(|\.extra\(|connection\.cursor|RawSQL|mark_safe|\|safe\b")
        offenders = []
        for path in list((root / "kino").rglob("*.py")) + list((root / "config").rglob("*.py")) + list((root / "templates").rglob("*.html")):
            if "migrations" in path.parts or path.name.startswith("test_") or path.name == "tests.py":
                continue
            for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if forbidden.search(line):
                    offenders.append(f"{path.relative_to(root)}:{n}: {line.strip()}")
        self.assertEqual(offenders, [], "Surowe SQL / mark_safe zabronione (użyj ORM)")


class ImageUploadTests(SecBase):
    def post_image(self, content, name="foto.png", ctype="image/png"):
        c = self.login_client()
        return c.post(f"/movie/{self.movie.id}/comment/",
                      {"body": "z obrazkiem", "image": SimpleUploadedFile(name, content, content_type=ctype)})

    def test_poprawny_png_dostaje_losowa_nazwe_bez_nazwy_uzytkownika(self):
        self.post_image(png_bytes(), name="../../etc/passwd.png")
        comment = Comment.objects.get()
        self.assertRegex(comment.image.name, r"^comments/[0-9a-f]{32}\.png$")

    def test_podszyty_plik_i_svg_sa_odrzucone(self):
        self.post_image(b"<html><script>alert(1)</script></html>", name="x.png")
        self.post_image(b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>', name="x.svg", ctype="image/svg+xml")
        self.post_image(b"GIF89a" + b"\x00" * 50, name="x.png")
        self.assertEqual(Comment.objects.count(), 0)

    def test_za_duzy_plik_jest_odrzucony(self):
        with mock.patch("kino.images.MAX_IMAGE_BYTES", 100):
            self.post_image(png_bytes((200, 200)))
        self.assertEqual(Comment.objects.count(), 0)

    def test_bomba_dekompresyjna_jest_odrzucona(self):
        with mock.patch("kino.images.MAX_IMAGE_PIXELS", 100):
            self.post_image(png_bytes((50, 50)))
        self.assertEqual(Comment.objects.count(), 0)

    def test_metadane_exif_sa_usuwane(self):
        exif = Image.Exif()
        exif[0x010F] = "AparatTajny"          # Make
        exif[0x8825] = {1: "N", 2: (52.0, 13.0, 0.0)}   # blok GPS
        original = png_bytes((30, 30), fmt="JPEG", exif=exif.tobytes())
        self.assertIn(b"AparatTajny", original)
        self.post_image(original, name="x.jpg", ctype="image/jpeg")
        stored = Comment.objects.get().image
        data = stored.read()
        self.assertNotIn(b"AparatTajny", data)
        with Image.open(io.BytesIO(data)) as im:
            self.assertEqual(len(im.getexif()), 0)

    def test_obrazek_serwowany_z_nosniff(self):
        self.post_image(png_bytes())
        comment = Comment.objects.get()
        r = self.client.get(f"/comment/{comment.id}/image/")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "image/png")
        self.assertEqual(r["X-Content-Type-Options"], "nosniff")


# --------------------------------------------------------------------------- 5. Nagłówki / CSP
class HeaderTests(SecBase):
    def test_nagłówki_bezpieczenstwa(self):
        r = self.client.get("/")
        csp = r["Content-Security-Policy"]
        self.assertIn("default-src 'self'", csp)
        self.assertIn("script-src 'self'", csp)
        self.assertIn("frame-ancestors 'none'", csp)
        self.assertIn("object-src 'none'", csp)
        self.assertNotIn("unsafe-inline", csp)
        self.assertNotIn("unsafe-eval", csp)
        self.assertEqual(r["X-Frame-Options"], "DENY")
        self.assertEqual(r["X-Content-Type-Options"], "nosniff")
        self.assertEqual(r["Referrer-Policy"], "same-origin")
        self.assertEqual(r["Cross-Origin-Opener-Policy"], "same-origin")
        self.assertIn("camera=()", r["Permissions-Policy"])

    @override_settings(SECURE_HSTS_SECONDS=31536000, SECURE_HSTS_INCLUDE_SUBDOMAINS=True)
    def test_hsts_przez_https(self):
        r = self.client.get("/", secure=True)
        self.assertEqual(r["Strict-Transport-Security"], "max-age=31536000; includeSubDomains")

    def test_zalogowany_nie_trafia_do_cache_przegladarki(self):
        r = self.login_client().get("/my/")
        self.assertIn("no-store", r["Cache-Control"])

    def test_strony_nie_maja_inline_skryptow_ani_stylow_blokowanych_przez_csp(self):
        Comment.objects.create(movie=self.movie, user=self.anna, body="x")
        pages = [(self.client, p) for p in ("/", f"/movie/{self.movie.id}/", f"/screening/{self.screening.id}/",
                                            "/register/", "/accounts/login/", "/accounts/password_reset/")]
        emp = self.login_client("pracownik")
        pages += [(emp, f"/movie/{self.movie.id}/"), (emp, "/my/"), (emp, "/accounts/sessions/"),
                  (emp, "/accounts/password_change/")]
        inline = re.compile(r'\sstyle\s*=|\son[a-z]+\s*=|<script(?![^>]*\ssrc=)[^>]*>', re.I)
        for client, path in pages:
            html = client.get(path).content.decode()
            self.assertIsNone(inline.search(html), f"inline kod na {path}: {inline.search(html)}")

    def test_panel_admina_jest_zgodny_z_csp(self):
        c = self.login_client("szef")
        inline = re.compile(r'\sstyle\s*=|\son[a-z]+\s*=|<script(?![^>]*\ssrc=)(?![^>]*type="application/json")[^>]*>', re.I)
        for path in ("/admin/", "/admin/kino/hall/", "/admin/kino/hall/add/", "/admin/kino/comment/",
                     "/admin/kino/screening/add/", "/admin/auth/user/", "/admin/kino/usersession/"):
            html = c.get(path).content.decode()
            self.assertIsNone(inline.search(html), f"admin {path}: {inline.search(html)}")

    def test_odmowa_dostepu_jest_logowana(self):
        c = self.login_client("pracownik")
        with self.assertLogs("kino.security", level="WARNING") as cm:
            c.get("/admin/auth/user/")
        self.assertTrue(any("permission denied" in line and "pracownik" in line for line in cm.output))


# --------------------------------------------------------------------------- Konta pracowników w panelu
class EmployeeAdminTests(SecBase):
    ADD = "/admin/kino/employee/add/"

    def payload(self, **over):
        data = {"username": "nowy_prac", "email": "nowy@kino.pl", "usable_password": "true",
                "password1": NEW_PASSWORD, "password2": NEW_PASSWORD}
        data.update(over)
        return data

    def test_administrator_tworzy_pracownika_z_panelu(self):
        c = self.login_client("szef")
        self.assertEqual(c.get(self.ADD).status_code, 200)
        r = c.post(self.ADD, self.payload())
        self.assertEqual(r.status_code, 302)
        u = User.objects.get(username="nowy_prac")
        self.assertTrue(u.is_staff)
        self.assertFalse(u.is_superuser)
        self.assertTrue(u.groups.filter(name=EMPLOYEE_GROUP).exists())
        self.assertTrue(u.has_perm("kino.add_hall"))
        self.assertTrue(u.has_perm("kino.delete_comment"))
        self.assertFalse(u.has_perm("auth.change_user"))
        self.assertTrue(self.login_client("nowy_prac", NEW_PASSWORD).get("/admin/").status_code == 200)

    def test_nie_da_sie_nadac_uprawnien_administratora_przez_formularz(self):
        c = self.login_client("szef")
        c.post(self.ADD, self.payload(is_superuser="on", is_staff="", user_permissions="1"))
        u = User.objects.get(username="nowy_prac")
        self.assertTrue(u.is_staff)
        self.assertFalse(u.is_superuser)
        self.assertEqual(u.user_permissions.count(), 0)
        # edycja też nie pozwala podnieść uprawnień
        c.post(f"/admin/kino/employee/{u.id}/change/", {
            "username": "nowy_prac", "email": "nowy@kino.pl", "is_active": "on", "is_superuser": "on"})
        u.refresh_from_db()
        self.assertFalse(u.is_superuser)

    def test_formularz_odrzuca_slabe_haslo_brak_emaila_i_duplikat(self):
        c = self.login_client("szef")
        c.post(self.ADD, self.payload(password1="krotkie", password2="krotkie"))
        c.post(self.ADD, self.payload(email=""))
        c.post(self.ADD, self.payload(username="ANNA"))
        c.post(self.ADD, self.payload(password2="Inne-Haslo-12345!"))
        self.assertFalse(User.objects.filter(username="nowy_prac").exists())
        self.assertEqual(User.objects.filter(username__iexact="anna").count(), 1)

    def test_lista_pokazuje_tylko_pracownikow(self):
        c = self.login_client("szef")
        page = c.get("/admin/kino/employee/").content.decode()
        self.assertIn(f"/admin/kino/employee/{self.employee.id}/change/", page)
        for other in (self.anna, self.bob, self.admin):      # zwykli użytkownicy i administrator nie są na liście
            self.assertNotIn(f"/admin/kino/employee/{other.id}/change/", page)

    def test_pracownik_ani_zwykly_uzytkownik_nie_widza_tej_sekcji(self):
        for name in ("pracownik", "bob"):
            c = self.login_client(name)
            for url in ("/admin/kino/employee/", self.ADD, f"/admin/kino/employee/{self.employee.id}/change/"):
                self.assertIn(c.get(url).status_code, (302, 403), (name, url))
        c = self.login_client("pracownik")
        r = c.post(self.ADD, self.payload(username="wspolnik"))
        self.assertIn(r.status_code, (302, 403))
        self.assertFalse(User.objects.filter(username="wspolnik").exists())
        self.assertNotIn("Pracownicy kina", c.get("/admin/").content.decode())

    def test_administrator_widzi_sekcje_w_panelu(self):
        self.assertContains(self.login_client("szef").get("/admin/"), "Pracownicy kina")

    def test_administrator_moze_zdezaktywowac_i_usunac_pracownika(self):
        c = self.login_client("szef")
        c.post(f"/admin/kino/employee/{self.employee.id}/change/", {
            "username": "pracownik", "email": "p@example.com"})       # brak is_active = wyłączone
        self.employee.refresh_from_db()
        self.assertFalse(self.employee.is_active)
        c.post(f"/admin/kino/employee/{self.employee.id}/delete/", {"post": "yes"})
        self.assertFalse(User.objects.filter(username="pracownik").exists())


# --------------------------------------------------------------------------- Nagłówki: iframe, HSTS, CSP, CSRF, Cache-Control
class FramingAndHeadersEverywhereTests(SecBase):
    """Nagłówki muszą być na KAŻDEJ stronie HTML, także na błędach 403/404 i w panelu admina."""

    def pages(self):
        Comment.objects.create(movie=self.movie, user=self.anna, body="x")
        anon = [self.client, "/", f"/movie/{self.movie.id}/", f"/screening/{self.screening.id}/", "/register/",
                "/accounts/login/", "/accounts/password_reset/", "/accounts/password_reset/done/",
                "/nie-ma-takiej-strony/", "/healthz/", "/admin/login/"]
        user, admin = self.login_client("anna"), self.login_client("szef")
        logged = [user, "/my/", "/accounts/sessions/", "/accounts/password_change/", "/admin/kino/hall/"]  # ostatni = 403
        adm = [admin, "/admin/", "/admin/kino/hall/", "/admin/kino/employee/", "/admin/auth/user/"]
        for group in (anon, logged, adm):
            client = group[0]
            for path in group[1:]:
                yield client, path

    def test_zadna_strona_nie_da_sie_osadzic_w_iframe(self):
        for client, path in self.pages():
            r = client.get(path)
            self.assertEqual(r["X-Frame-Options"], "DENY", path)
            self.assertIn("frame-ancestors 'none'", r["Content-Security-Policy"], path)

    def test_csp_na_kazdej_stronie_bez_unsafe(self):
        for client, path in self.pages():
            csp = client.get(path)["Content-Security-Policy"]
            for must in ("default-src 'self'", "script-src 'self'", "style-src 'self'", "object-src 'none'",
                         "base-uri 'self'", "form-action 'self'"):
                self.assertIn(must, csp, path)
            self.assertNotIn("unsafe", csp, path)
            self.assertNotIn("*", csp.replace("'self'", ""), path)

    def test_cache_control_no_store_na_kazdej_stronie_dynamicznej(self):
        for client, path in self.pages():
            cc = client.get(path)["Cache-Control"]
            self.assertIn("no-store", cc, path)
            self.assertIn("no-cache", cc, path)
            self.assertIn("private", cc, path)

    def test_obrazek_komentarza_zachowuje_wlasny_cache_prywatny(self):
        c = self.login_client()
        c.post(f"/movie/{self.movie.id}/comment/",
               {"body": "z obrazkiem", "image": SimpleUploadedFile("a.png", png_bytes(), content_type="image/png")})
        r = c.get(f"/comment/{Comment.objects.get().id}/image/")
        self.assertEqual(r["Cache-Control"], "private, max-age=3600")

    @override_settings(SECURE_HSTS_SECONDS=31536000, SECURE_HSTS_INCLUDE_SUBDOMAINS=True)
    def test_hsts_na_stronach_https(self):
        for path in ("/", "/accounts/login/", "/nie-ma-takiej-strony/"):
            r = self.client.get(path, secure=True)
            self.assertEqual(r["Strict-Transport-Security"], "max-age=31536000; includeSubDomains", path)

    def test_hsts_domyslnie_rok_na_produkcji(self):
        import os, subprocess, sys
        env = dict(os.environ, DJANGO_DEBUG="0", DJANGO_SECRET_KEY="x" * 60, DJANGO_ALLOWED_HOSTS="a.pl",
                   DJANGO_SETTINGS_MODULE="config.settings")
        env.pop("DJANGO_HSTS_SECONDS", None)
        out = subprocess.run([sys.executable, "-c",
                              "from django.conf import settings as s; print(s.SECURE_HSTS_SECONDS, s.SECURE_HSTS_INCLUDE_SUBDOMAINS)"],
                             cwd=settings.BASE_DIR, env=env, capture_output=True, text=True)
        self.assertEqual(out.stdout.split()[-2:], ["31536000", "True"], out.stderr)

    def test_dodatkowe_naglowki_na_kazdej_stronie(self):
        for client, path in self.pages():
            r = client.get(path)
            self.assertEqual(r["X-Content-Type-Options"], "nosniff", path)
            self.assertEqual(r["Referrer-Policy"], "same-origin", path)
            self.assertEqual(r["Cross-Origin-Opener-Policy"], "same-origin", path)
            self.assertIn("camera=()", r["Permissions-Policy"], path)


class CsrfProtectionTests(SecBase):
    """Klient testowy domyślnie POMIJA sprawdzanie CSRF, tu wymuszamy je jak w przeglądarce."""

    def strict(self):
        from django.test import Client
        return Client(enforce_csrf_checks=True)

    def token_from(self, client, url="/accounts/login/"):
        html = client.get(url).content.decode()
        return re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', html).group(1)

    def test_post_bez_tokenu_jest_odrzucony_na_wszystkich_formularzach(self):
        c = self.strict()
        c.post("/accounts/login/", {"username": "anna", "password": PASSWORD})   # token cookie ustawiony przy GET
        for url, data in (("/accounts/login/", {"username": "anna", "password": PASSWORD}),
                          ("/register/", {"username": "x1", "email": "x1@example.com", "password": PASSWORD}),
                          ("/accounts/password_reset/", {"email": "anna@example.com"})):
            r = c.post(url, data)
            self.assertEqual(r.status_code, 403, url)
        self.assertNotIn("_auth_user_id", c.session)
        self.assertFalse(User.objects.filter(username="x1").exists())
        self.assertEqual(len(mail.outbox), 0)

    def test_zalogowany_post_bez_tokenu_nie_zmienia_danych(self):
        c = self.strict()
        token = self.token_from(c)
        c.post("/accounts/login/", {"username": "anna", "password": PASSWORD, "csrfmiddlewaretoken": token})
        Comment.objects.all().delete()
        victim = Comment.objects.create(movie=self.movie, user=self.anna, body="moj komentarz")
        for url, data in ((f"/comment/{victim.id}/delete/", {}),
                          (f"/movie/{self.movie.id}/rate/", {"stars": 9}),
                          (f"/movie/{self.movie.id}/comment/", {"body": "obcy zapis"}),
                          (f"/screening/{self.screening.id}/book/", {"seats": ["1-1"]}),
                          ("/accounts/logout/", {}),
                          ("/accounts/sessions/revoke-others/", {})):
            self.assertEqual(c.post(url, data).status_code, 403, url)
        self.assertTrue(Comment.objects.filter(id=victim.id).exists())
        self.assertEqual(Comment.objects.count(), 1)
        self.assertFalse(Rating.objects.exists())
        self.assertFalse(Reservation.objects.exists())
        self.assertIn("_auth_user_id", c.session)            # nie został wylogowany przez cudzy formularz

    def test_zly_token_jest_odrzucony_a_poprawny_przyjety(self):
        c = self.strict()
        self.token_from(c)
        r = c.post("/accounts/login/", {"username": "anna", "password": PASSWORD, "csrfmiddlewaretoken": "zly" * 20})
        self.assertEqual(r.status_code, 403)
        r = c.post("/accounts/login/", {"username": "anna", "password": PASSWORD,
                                        "csrfmiddlewaretoken": self.token_from(c)})
        self.assertEqual(r.status_code, 302)
        self.assertIn("_auth_user_id", c.session)

    def test_naglowek_origin_z_obcej_domeny_jest_odrzucony(self):
        c = self.strict()
        token = self.token_from(c)
        r = c.post("/accounts/login/", {"username": "anna", "password": PASSWORD, "csrfmiddlewaretoken": token},
                   secure=True, HTTP_ORIGIN="https://evil.example", HTTP_REFERER="https://evil.example/")
        self.assertEqual(r.status_code, 403)

    def test_bledy_csrf_sa_logowane_i_maja_czytelna_strone(self):
        c = self.strict()
        with self.assertLogs("kino.security", level="WARNING") as cm:
            r = c.post("/accounts/login/", {"username": "anna", "password": PASSWORD})
        self.assertEqual(r.status_code, 403)
        self.assertContains(r, "token CSRF", status_code=403)
        self.assertTrue(any("csrf failure" in line and "/accounts/login/" in line for line in cm.output))

    def test_kazdy_formularz_post_ma_token_csrf(self):
        Comment.objects.create(movie=self.movie, user=self.anna, body="x")
        Reservation.objects.create(user=self.anna, screening=self.screening, seat_row=1, seat_col=1)
        user, emp = self.login_client("anna"), self.login_client("pracownik")
        pages = [(self.client, p) for p in ("/accounts/login/", "/register/", "/accounts/password_reset/",
                                            f"/screening/{self.screening.id}/", f"/movie/{self.movie.id}/")]
        pages += [(user, p) for p in (f"/movie/{self.movie.id}/", f"/screening/{self.screening.id}/", "/my/",
                                      "/accounts/sessions/", "/accounts/password_change/")]
        pages += [(emp, f"/movie/{self.movie.id}/")]
        form_re = re.compile(r"<form\b[^>]*method=[\"']?post[\"']?[^>]*>(.*?)</form>", re.I | re.S)
        checked = 0
        for client, path in pages:
            for body in form_re.findall(client.get(path).content.decode()):
                self.assertIn("csrfmiddlewaretoken", body, f"formularz POST bez tokenu CSRF na {path}")
                checked += 1
        self.assertGreater(checked, 10)

    def test_ustawienia_csrf(self):
        self.assertTrue(settings.CSRF_COOKIE_HTTPONLY)
        self.assertEqual(settings.CSRF_COOKIE_SAMESITE, "Lax")
        self.assertIn("django.middleware.csrf.CsrfViewMiddleware", settings.MIDDLEWARE)
        self.assertEqual(settings.CSRF_FAILURE_VIEW, "kino.views.csrf_failure")
