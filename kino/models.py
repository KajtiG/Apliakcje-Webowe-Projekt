from django.db import models
from django.contrib.auth.models import User
from django.core.validators import MinValueValidator, MaxValueValidator, MaxLengthValidator
from auditlog.registry import auditlog
from django.db.models.signals import post_delete
from django.dispatch import receiver
from django.utils import timezone
import logging

logger = logging.getLogger("kino")


class Movie(models.Model):
    title = models.CharField(max_length=255)
    description = models.TextField()
    year = models.IntegerField(null=True, blank=True,
                               validators=[MinValueValidator(1888), MaxValueValidator(2100)])
    duration = models.IntegerField(null=True, blank=True,
                                   validators=[MinValueValidator(1), MaxValueValidator(600)])

    def __str__(self):
        return self.title


class Hall(models.Model):
    """Sala kinowa: nazwa oraz układ miejsc (rzędy x kolumny)."""
    name = models.CharField(max_length=100, unique=True)
    seat_rows = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(30)])
    seat_cols = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(40)])

    def __str__(self):
        return self.name


class Screening(models.Model):
    movie = models.ForeignKey(Movie, on_delete=models.CASCADE, related_name='screenings')
    starts_at = models.DateTimeField()
    hall = models.ForeignKey(Hall, on_delete=models.PROTECT, related_name='screenings')

    @property
    def seat_rows(self):
        return self.hall.seat_rows

    @property
    def seat_cols(self):
        return self.hall.seat_cols

    def __str__(self):
        when = timezone.localtime(self.starts_at).strftime("%d.%m.%Y %H:%M")
        return f"{self.movie.title} - {when} ({self.hall.name})"


class Reservation(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    screening = models.ForeignKey(Screening, on_delete=models.CASCADE)
    seat_row = models.IntegerField()
    seat_col = models.IntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('screening', 'seat_row', 'seat_col')


class Rating(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    movie = models.ForeignKey(Movie, on_delete=models.CASCADE, related_name='ratings')
    stars = models.IntegerField(validators=[MinValueValidator(1), MaxValueValidator(10)])

    class Meta:
        unique_together = ('user', 'movie')


class Comment(models.Model):
    movie = models.ForeignKey(Movie, on_delete=models.CASCADE, related_name='comments')
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    body = models.TextField(max_length=1000, validators=[MaxLengthValidator(1000)])
    created_at = models.DateTimeField(auto_now_add=True)
    image = models.ImageField(upload_to='comments/', null=True, blank=True)


class Employee(User):
    """Proxy modelu User: widok „Pracownicy kina” w panelu admina (bez własnej tabeli)."""
    class Meta:
        proxy = True
        verbose_name = "Pracownik kina"
        verbose_name_plural = "Pracownicy kina"


class UserSession(models.Model):
    """Śledzone sesje zalogowanych użytkowników (monitoring i zdalne kończenie sesji)."""
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='tracked_sessions')
    session_key = models.CharField(max_length=40, unique=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    last_activity = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['-last_activity']

    def __str__(self):
        return f"{self.user.get_username()} @ {self.ip or '?'}"


class ThrottleHit(models.Model):
    """Pojedyncze zdarzenie do limitowania częstotliwości (reset hasła, rejestracja).

    Przechowywane w bazie, więc limit działa wspólnie dla wielu workerów i replik.
    Klucz jest hashem (np. adresu e-mail), więc nie trzymamy danych osobowych.
    """
    scope = models.CharField(max_length=32)
    key = models.CharField(max_length=64)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        indexes = [models.Index(fields=['scope', 'key', 'created_at'])]


# Dziennik zmian (kto, co, kiedy). Hasła i last_login nie trafiają do dziennika.
auditlog.register(Comment)
auditlog.register(Reservation)
auditlog.register(Movie)
auditlog.register(Hall)
auditlog.register(Screening)
auditlog.register(Rating)
auditlog.register(User, exclude_fields=['password', 'last_login'])


@receiver(post_delete, sender=Comment)
def delete_comment_image(sender, instance, **kwargs):
    """Po usunięciu komentarza kasujemy też plik z Blob Storage (inaczej zostają osierocone pliki)."""
    if instance.image:
        try:
            instance.image.delete(save=False)
        except Exception:
            logger.exception("could not delete image %s from storage", instance.image.name)
