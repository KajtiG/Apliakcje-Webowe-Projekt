from django.shortcuts import render, get_object_or_404, redirect
from django.db.models import Avg, Count
from django.utils import timezone
from .models import Movie, Screening, Reservation, Comment, Rating, UserSession
from .forms import RegisterForm, RatingForm, CommentForm, BookingForm
from .utils import client_ip, throttle_allow
from django.conf import settings
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.models import User
from django.contrib.auth.decorators import login_required
from django.contrib.sessions.models import Session
from django.contrib import messages
from django.db import transaction, IntegrityError
from django.urls import reverse
from django.core.files.storage import default_storage
from django.http import FileResponse, Http404, HttpResponse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST
from django.views.defaults import permission_denied as default_permission_denied
import logging
import os

# Logger aplikacji - trafia na stdout (Container Apps -> Log Analytics)
logger = logging.getLogger("kino")
# Zdarzenia bezpieczeństwa (logowania, sesje, odmowy dostępu)
security_log = logging.getLogger("kino.security")

# Serwujemy tylko te typy (po rozszerzeniu) - bez SVG/HTML, żeby uniknąć XSS
IMAGE_CONTENT_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png"}


def _flash_errors(request, form):
    for errors in form.errors.values():
        for error in errors:
            messages.error(request, error)


def _safe_next(request):
    """Adres po zalogowaniu: tylko własna domena (blokuje open redirect, także z '\\' i '//')."""
    candidate = request.POST.get("next") or request.GET.get("next", "")
    if candidate and url_has_allowed_host_and_scheme(
            candidate, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return candidate
    return reverse("index")


def index(request):
    movies = Movie.objects.annotate(
        avg_rating=Avg('ratings__stars'),
        votes=Count('ratings')
    ).order_by('title')

    return render(request, 'index.html', {'movies': movies})

def movie_detail(request, movie_id):
    movie = get_object_or_404(Movie.objects.annotate(
        avg_rating=Avg('ratings__stars'),
        votes=Count('ratings')
    ), id=movie_id)

    screenings = (movie.screenings.filter(starts_at__gt=timezone.now())
                  .select_related('hall').order_by('starts_at'))
    comments = movie.comments.select_related('user').order_by('-created_at')

    my_rating = None
    if request.user.is_authenticated:
        rating_obj = Rating.objects.filter(user=request.user, movie=movie).first()
        if rating_obj:
            my_rating = rating_obj.stars

    context = {
        'movie': movie,
        'screenings': screenings,
        'comments': comments,
        'my_rating': my_rating,
        'stars_range': range(1, 11)
    }
    return render(request, 'movie.html', context)

def screening_detail(request, screening_id):
    screening = get_object_or_404(Screening.objects.select_related('movie', 'hall'), id=screening_id)

    # Pobieranie zajętych miejsc i przypisywanie ich do słownika wg współrzędnych
    reservations = Reservation.objects.filter(screening=screening)
    taken_seats = {(r.seat_row, r.seat_col): r.user_id for r in reservations}

    seating_grid = []
    for r in range(1, screening.seat_rows + 1):
        row_data = {'row_num': r, 'seats': []}
        for c in range(1, screening.seat_cols + 1):
            status = 'free'
            if (r, c) in taken_seats:
                if request.user.is_authenticated and taken_seats[(r, c)] == request.user.id:
                    status = 'mine'
                else:
                    status = 'taken'
            row_data['seats'].append({'col_num': c, 'status': status})
        seating_grid.append(row_data)

    return render(request, 'screening.html', {
        's': screening,
        'seating_grid': seating_grid
    })


def register_view(request):
    if request.method == 'POST':
        ip = client_ip(request)
        if not throttle_allow("register", ip, 10, 3600):
            security_log.warning("register throttled ip=%s", ip)
            messages.error(request, "Zbyt wiele prób rejestracji. Spróbuj ponownie za godzinę.")
            return render(request, 'register.html', status=429)

        form = RegisterForm(request.POST)
        if form.is_valid():
            data = form.cleaned_data
            User.objects.create_user(username=data['username'], email=data['email'],
                                     password=data['password'])
            logger.info("register ok user=%r ip=%s", data['username'], ip)
            messages.success(request, "Konto utworzone. Możesz się zalogować.")
            return redirect('login')
        _flash_errors(request, form)

    return render(request, 'register.html')


def login_view(request):
    """Jedyny widok logowania (pod /accounts/login/, nazwa 'login').

    Przechodzi przez authenticate(request, ...), więc django-axes liczy próby i blokuje konto.
    """
    if request.user.is_authenticated:
        return redirect('index')

    if request.method == 'POST':
        username = request.POST.get('username', '').strip()[:150]
        password = request.POST.get('password', '')
        # Hasła nie obcinamy (ASVS V6.2.8). Dłuższego niż limit nie da się ustawić
        # (MaximumLengthValidator), więc odrzucamy je od razu, bez kosztownego haszowania.
        if len(password) > settings.PASSWORD_MAX_LENGTH:
            security_log.warning("login rejected: password too long user=%r ip=%s",
                                 username, client_ip(request))
            messages.error(request, f"Hasło może mieć maksymalnie {settings.PASSWORD_MAX_LENGTH} znaków.")
            return render(request, 'registration/login.html', status=400)

        user = authenticate(request, username=username, password=password)

        if user is not None:
            login(request, user)   # zmienia token sesji (cycle_key/flush) - ochrona przed session fixation
            logger.info("login ok user=%r ip=%s", username, client_ip(request))
            return redirect(_safe_next(request))
        messages.error(request, "Nieprawidłowy login lub hasło.")

    return render(request, 'registration/login.html')

@require_POST
def logout_view(request):
    logger.info("logout user=%r", request.user.get_username())
    logout(request)
    response = redirect('index')
    # ASVS 5.0 V14.3.1: po wylogowaniu przeglądarka czyści dane tej witryny - pamięć podręczną
    # (strony z danymi użytkownika), ciasteczka (sesja, CSRF) i magazyny (localStorage itp.).
    # Działa tylko w bezpiecznym kontekście (HTTPS lub localhost); starsze przeglądarki go ignorują.
    response["Clear-Site-Data"] = '"cache", "cookies", "storage"'
    return response

@login_required
@require_POST
def rate_movie(request, movie_id):
    movie = get_object_or_404(Movie, id=movie_id)
    form = RatingForm(request.POST)
    if form.is_valid():
        Rating.objects.update_or_create(
            user=request.user, movie=movie,
            defaults={'stars': form.cleaned_data['stars']}
        )
        messages.success(request, "Twoja ocena została zapisana.")
    else:
        _flash_errors(request, form)
    return redirect('movie', movie_id=movie.id)

@login_required
@require_POST
def add_comment(request, movie_id):
    movie = get_object_or_404(Movie, id=movie_id)
    form = CommentForm(request.POST, request.FILES)
    if form.is_valid():
        image = form.cleaned_data['image']
        comment = Comment.objects.create(user=request.user, movie=movie,
                                         body=form.cleaned_data['body'], image=image)
        logger.info("comment added id=%s movie=%s user=%r has_image=%s",
                    comment.id, movie.id, request.user.get_username(), bool(image))
    else:
        _flash_errors(request, form)
    return redirect(f"{reverse('movie', args=[movie.id])}#komentarze")

@login_required
@require_POST
def delete_comment(request, comment_id):
    comment = get_object_or_404(Comment, id=comment_id)
    movie_id = comment.movie.id

    # Autor lub osoba z uprawnieniem do usuwania komentarzy (pracownik kina, administrator)
    if request.user == comment.user or request.user.has_perm('kino.delete_comment'):
        security_log.info("comment deleted id=%s author=%r by=%r",
                          comment_id, comment.user.get_username(), request.user.get_username())
        comment.delete()
        messages.success(request, "Komentarz został pomyślnie usunięty.")
    else:
        security_log.warning("comment delete denied id=%s by=%r", comment_id, request.user.get_username())
        messages.error(request, "Nie masz uprawnień do usunięcia tego komentarza.")

    return redirect(f"{reverse('movie', args=[movie_id])}#komentarze")

@login_required
@require_POST
def book_seats(request, screening_id):
    screening = get_object_or_404(Screening.objects.select_related('hall'), id=screening_id)

    if screening.starts_at <= timezone.now():
        messages.error(request, "Ten seans już się rozpoczął.")
        return redirect('screening', screening_id=screening.id)

    form = BookingForm(request.POST, screening)
    if not form.is_valid():
        _flash_errors(request, form)
        return redirect('screening', screening_id=screening.id)

    seats_to_book = form.cleaned_data['seats']
    try:
        with transaction.atomic():
            for r, c in seats_to_book:
                Reservation.objects.create(
                    user=request.user,
                    screening=screening,
                    seat_row=r,
                    seat_col=c
                )
        logger.info("reservation created screening=%s user=%r seats=%s",
                    screening.id, request.user.get_username(), sorted(seats_to_book))
        messages.success(request, f"Zarezerwowano miejsc: {len(seats_to_book)}.")
        return redirect('my_reservations')
    except IntegrityError:
        logger.warning("reservation conflict screening=%s user=%r seats=%s",
                       screening.id, request.user.get_username(), sorted(seats_to_book))
        messages.error(request, "Któreś z wybranych miejsc zostało właśnie zajęte. Wybierz inne.")

    return redirect('screening', screening_id=screening.id)

@login_required
def my_reservations(request):
    reservations = Reservation.objects.filter(user=request.user).select_related('screening__movie', 'screening__hall').order_by('screening__starts_at', 'seat_row', 'seat_col')

    # Przekształcenie danych do formatu oczekiwanego przez szablon my.html
    res_list = [{
        'id': r.id,
        'seat_row': r.seat_row,
        'seat_col': r.seat_col,
        'screening_id': r.screening.id,
        'starts_at': r.screening.starts_at,
        'hall': r.screening.hall.name,
        'title': r.screening.movie.title
    } for r in reservations]

    return render(request, 'my.html', {'reservations': res_list})

@login_required
@require_POST
def cancel_reservation(request, res_id):
    # Cudza rezerwacja = 404 (nie ujawniamy, że istnieje)
    reservation = get_object_or_404(Reservation, id=res_id, user=request.user)
    logger.info("reservation cancelled id=%s user=%r", res_id, request.user.get_username())
    reservation.delete()
    messages.success(request, "Rezerwacja anulowana.")
    return redirect('my_reservations')


@login_required
def my_sessions(request):
    """Lista aktywnych sesji zalogowanego użytkownika (urządzenia, IP, ostatnia aktywność)."""
    current_key = request.session.session_key
    alive = set(Session.objects.filter(
        session_key__in=UserSession.objects.filter(user=request.user).values('session_key'),
        expire_date__gt=timezone.now()).values_list('session_key', flat=True))
    sessions = [{'obj': s, 'current': s.session_key == current_key}
                for s in UserSession.objects.filter(user=request.user) if s.session_key in alive]
    return render(request, 'sessions.html', {'sessions': sessions,
                                             'idle_minutes': settings.SESSION_COOKIE_AGE // 60})


@login_required
@require_POST
def revoke_session(request, pk):
    target = get_object_or_404(UserSession, pk=pk, user=request.user)   # tylko własne sesje
    if target.session_key == request.session.session_key:
        messages.error(request, "To jest bieżąca sesja. Użyj przycisku „Wyloguj”.")
    else:
        Session.objects.filter(session_key=target.session_key).delete()
        target.delete()
        security_log.info("session revoked by owner user=%r ip=%s", request.user.get_username(), client_ip(request))
        messages.success(request, "Sesja została zakończona.")
    return redirect('my_sessions')


@login_required
@require_POST
def revoke_other_sessions(request):
    from .utils import end_other_sessions
    count = end_other_sessions(request.user, keep_key=request.session.session_key)
    security_log.info("other sessions revoked user=%r count=%s", request.user.get_username(), count)
    messages.success(request, f"Zakończono pozostałe sesje: {count}.")
    return redirect('my_sessions')


def custom_lockout_response(request, credentials, *args, **kwargs):
    security_log.warning("account locked user=%r ip=%s", (credentials or {}).get("username"), client_ip(request))
    minutes = max(int(settings.AXES_COOLOFF_TIME.total_seconds() // 60), 1)
    messages.error(request, f"Twoje konto zostało zablokowane z powodu zbyt wielu nieudanych prób logowania. Spróbuj ponownie za {minutes} min.")
    return redirect(reverse('login'))


def permission_denied(request, exception=None):
    """Handler 403: zapisuje odmowę dostępu w logach bezpieczeństwa."""
    security_log.warning("permission denied user=%r path=%s ip=%s",
                         request.user.get_username() or "anonymous", request.path, client_ip(request))
    return default_permission_denied(request, exception)


def csrf_failure(request, reason=""):
    """Widok błędu CSRF (brak lub zły token): zapis w logach bezpieczeństwa + czytelna strona 403."""
    security_log.warning("csrf failure user=%r path=%s method=%s ip=%s reason=%s",
                         request.user.get_username() or "anonymous", request.path, request.method,
                         client_ip(request), reason)
    return render(request, "csrf_failure.html", status=403)


def healthz(request):
    """Probe dla Application Gateway i Container Apps - bez dotykania bazy."""
    # ASVS 5.0 V4.1.1: każda odpowiedź z treścią podaje Content-Type z kodowaniem znaków.
    # Przy jawnym content_type Django nie dopisuje charset, więc podajemy go sami.
    return HttpResponse("ok", content_type="text/plain; charset=utf-8")


def comment_image(request, comment_id):
    """Obrazki z Blob Storage idą przez aplikację (Blob jest prywatny, bez dostępu z internetu)."""
    comment = get_object_or_404(Comment, id=comment_id)
    if not comment.image:
        raise Http404
    ctype = IMAGE_CONTENT_TYPES.get(os.path.splitext(comment.image.name)[1].lower())
    if ctype is None:
        raise Http404
    try:
        f = default_storage.open(comment.image.name, "rb")
    except FileNotFoundError:
        raise Http404
    resp = FileResponse(f, content_type=ctype)
    resp["Cache-Control"] = "private, max-age=3600"
    resp["X-Content-Type-Options"] = "nosniff"
    return resp
