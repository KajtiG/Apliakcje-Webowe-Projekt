"""Walidatory haseł używane w AUTH_PASSWORD_VALIDATORS (rejestracja, zmiana i reset hasła)."""
from django.core.exceptions import ValidationError


class MaximumLengthValidator:
    """Odrzuca hasła dłuższe niż limit (OWASP ASVS 5.0 V6.2.8).

    Hasło nigdy nie jest obcinane: za długie zostaje odrzucone z komunikatem.
    Ten sam limit (settings.PASSWORD_MAX_LENGTH) sprawdza widok logowania, więc hasło,
    które dało się ustawić, zawsze da się też wpisać przy logowaniu. Limit chroni też
    przed kosztownym haszowaniem (PBKDF2) bardzo długich danych.
    """

    def __init__(self, max_length=128):
        self.max_length = max_length

    def validate(self, password, user=None):
        if len(password) > self.max_length:
            raise ValidationError(
                "Hasło może mieć maksymalnie %(max_length)d znaków.",
                code="password_too_long",
                params={"max_length": self.max_length},
            )

    def get_help_text(self):
        return f"Hasło może mieć maksymalnie {self.max_length} znaków."
