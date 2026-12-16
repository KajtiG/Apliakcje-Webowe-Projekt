"""Formularze z walidacją wszystkich danych przesyłanych przez użytkownika."""
from django import forms
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.validators import UnicodeUsernameValidator
from django.core.exceptions import ValidationError

from .images import sanitize_image

MAX_SEATS_PER_BOOKING = 10


class RegisterForm(forms.Form):
    username = forms.CharField(min_length=3, max_length=150, strip=True,
                               validators=[UnicodeUsernameValidator()],
                               error_messages={"min_length": "Login min. 3 znaki."})
    email = forms.EmailField(max_length=254,
                             error_messages={"invalid": "Podaj poprawny adres e-mail."})
    # Limit długości sprawdza MaximumLengthValidator w validate_password (wspólny dla
    # rejestracji, zmiany i resetu hasła), więc pole nie ma własnego max_length.
    password = forms.CharField(strip=False)

    def clean_username(self):
        username = self.cleaned_data["username"]
        if User.objects.filter(username__iexact=username).exists():
            raise ValidationError("Taki użytkownik już istnieje.")
        return username

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise ValidationError("Ten adres e-mail jest już używany.")
        return email

    def clean(self):
        data = super().clean()
        password = data.get("password")
        if password and data.get("username") and data.get("email"):
            # Te same walidatory co przy resecie hasła (AUTH_PASSWORD_VALIDATORS)
            candidate = User(username=data["username"], email=data["email"])
            try:
                validate_password(password, user=candidate)
            except ValidationError as e:
                self.add_error("password", e)
        return data


class RatingForm(forms.Form):
    stars = forms.IntegerField(min_value=1, max_value=10,
                               error_messages={"invalid": "Ocena musi być liczbą od 1 do 10.",
                                               "min_value": "Ocena musi być liczbą od 1 do 10.",
                                               "max_value": "Ocena musi być liczbą od 1 do 10.",
                                               "required": "Ocena musi być liczbą od 1 do 10."})


class CommentForm(forms.Form):
    body = forms.CharField(max_length=1000, strip=True,
                           error_messages={"required": "Komentarz musi mieć od 1 do 1000 znaków.",
                                           "max_length": "Komentarz musi mieć od 1 do 1000 znaków."})
    image = forms.FileField(required=False)

    def clean_image(self):
        f = self.cleaned_data.get("image")
        return sanitize_image(f) if f else None


class BookingForm(forms.Form):
    """Wybrane miejsca: tylko istniejące w sali, bez duplikatów, z limitem na jedną rezerwację."""
    seats = forms.MultipleChoiceField(
        choices=[],
        error_messages={"required": "Wybierz co najmniej jedno miejsce.",
                        "invalid_choice": "Wybrano nieprawidłowe miejsce."},
    )

    def __init__(self, data, screening):
        super().__init__(data)
        self.fields["seats"].choices = [
            (f"{r}-{c}", f"{r}-{c}")
            for r in range(1, screening.seat_rows + 1)
            for c in range(1, screening.seat_cols + 1)
        ]

    def clean_seats(self):
        raw = list(dict.fromkeys(self.cleaned_data["seats"]))   # bez duplikatów
        if len(raw) > MAX_SEATS_PER_BOOKING:
            raise ValidationError(f"Jednorazowo można zarezerwować maksymalnie {MAX_SEATS_PER_BOOKING} miejsc.")
        return [tuple(int(x) for x in s.split("-")) for s in raw]
