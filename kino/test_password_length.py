"""OWASP ASVS 5.0 V6.2.8: hasło jest sprawdzane dokładnie tak, jak je wpisano (bez obcinania).

Jeden limit długości (settings.PASSWORD_MAX_LENGTH) obowiązuje przy rejestracji, zmianie,
resecie hasła i logowaniu. Za długie hasło jest odrzucane z komunikatem.
"""
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.auth.tokens import default_token_generator
from django.core.exceptions import ValidationError
from django.test import Client
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from kino.test_app import PASSWORD
from kino.test_security import SecBase
from kino.validators import MaximumLengthValidator

LIMIT = settings.PASSWORD_MAX_LENGTH
MAX_OK = ("Kino-haslo-9x!" * 20)[:LIMIT]          # dokładnie LIMIT znaków, spełnia pozostałe walidatory
TOO_LONG = MAX_OK + "Z"                           # LIMIT + 1 znaków


class PasswordMaxLengthValidatorTests(SecBase):
    def test_limit_to_128_znakow(self):
        self.assertEqual(LIMIT, 128)
        self.assertEqual(len(MAX_OK), 128)
        self.assertEqual(len(TOO_LONG), 129)

    def test_walidator_przepuszcza_limit_i_odrzuca_dluzsze(self):
        v = MaximumLengthValidator(max_length=LIMIT)
        v.validate(MAX_OK)
        with self.assertRaises(ValidationError) as ctx:
            v.validate(TOO_LONG)
        self.assertEqual(ctx.exception.code, "password_too_long")
        self.assertIn("128", v.get_help_text())

    def test_walidator_jest_w_auth_password_validators(self):
        names = [v["NAME"] for v in settings.AUTH_PASSWORD_VALIDATORS]
        self.assertIn("kino.validators.MaximumLengthValidator", names)


class LoginPasswordNotTruncatedTests(SecBase):
    def test_haslo_o_dlugosci_limitu_dziala_przy_logowaniu(self):
        self.anna.set_password(MAX_OK)
        self.anna.save()
        r = self.client.post("/accounts/login/", {"username": "anna", "password": MAX_OK})
        self.assertEqual(r.status_code, 302)
        self.assertIn("_auth_user_id", self.client.session)

    def test_za_dlugie_haslo_jest_odrzucone_a_nie_obciete(self):
        # Gdyby login obcinał hasło do 128 znaków, ta próba by się udała (pierwsze 128 znaków pasuje).
        self.anna.set_password(MAX_OK)
        self.anna.save()
        r = self.client.post("/accounts/login/", {"username": "anna", "password": TOO_LONG})
        self.assertEqual(r.status_code, 400)
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertContains(r, "maksymalnie 128 znaków", status_code=400)

    def test_haslo_rozniace_sie_wielkoscia_liter_nie_pasuje(self):
        r = self.client.post("/accounts/login/", {"username": "anna", "password": PASSWORD.upper()})
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertEqual(r.status_code, 200)

    def test_pola_hasel_w_szablonach_nie_maja_maxlength(self):
        # Atrybut maxlength po cichu obcina wklejone hasło w przeglądarce.
        base = Path(settings.BASE_DIR) / "templates"
        for name in ("registration/login.html", "register.html"):
            html = (base / name).read_text(encoding="utf-8")
            for tag in [t for t in html.split("<input") if 'type="password"' in t]:
                self.assertNotIn("maxlength", tag.split(">")[0], name)


class SetPasswordLimitTests(SecBase):
    def register(self, password):
        return self.client.post("/register/", {
            "username": "swiezy", "email": "swiezy@example.com", "password": password})

    def test_rejestracja_przyjmuje_limit_i_odrzuca_dluzsze(self):
        self.register(TOO_LONG)
        self.assertFalse(User.objects.filter(username="swiezy").exists())
        self.register(MAX_OK)
        self.assertTrue(User.objects.get(username="swiezy").check_password(MAX_OK))

    def test_zmiana_hasla_odrzuca_za_dlugie(self):
        c = self.login_client()
        r = c.post("/accounts/password_change/", {
            "old_password": PASSWORD, "new_password1": TOO_LONG, "new_password2": TOO_LONG})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "maksymalnie 128 znaków")
        self.anna.refresh_from_db()
        self.assertTrue(self.anna.check_password(PASSWORD))

    def test_zmiana_hasla_przyjmuje_limit(self):
        c = self.login_client()
        r = c.post("/accounts/password_change/", {
            "old_password": PASSWORD, "new_password1": MAX_OK, "new_password2": MAX_OK})
        self.assertEqual(r.status_code, 302)
        self.anna.refresh_from_db()
        self.assertTrue(self.anna.check_password(MAX_OK))

    def test_reset_hasla_odrzuca_za_dlugie(self):
        self.anna.refresh_from_db()
        uid = urlsafe_base64_encode(force_bytes(self.anna.pk))
        url = f"/accounts/reset/{uid}/{default_token_generator.make_token(self.anna)}/"
        c = Client()
        set_url = c.get(url)["Location"]
        r = c.post(set_url, {"new_password1": TOO_LONG, "new_password2": TOO_LONG})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "maksymalnie 128 znaków")
        self.anna.refresh_from_db()
        self.assertTrue(self.anna.check_password(PASSWORD))
