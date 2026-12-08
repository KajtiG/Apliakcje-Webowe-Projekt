from django import forms
from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from django.contrib.auth.forms import AdminUserCreationForm
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.db.models import Max
from django.contrib.sessions.models import Session
from django.utils import timezone
from .apps import EMPLOYEE_GROUP, ensure_employee_group
from .models import Movie, Hall, Screening, Reservation, Rating, Comment, UserSession, Employee


@admin.register(Movie)
class MovieAdmin(admin.ModelAdmin):
    list_display = ("title", "year", "duration")
    search_fields = ("title",)


class HallForm(forms.ModelForm):
    class Meta:
        model = Hall
        fields = "__all__"

    def clean(self):
        data = super().clean()
        rows, cols = data.get("seat_rows"), data.get("seat_cols")
        if self.instance.pk and rows and cols:
            # Nie wolno zmniejszyć sali tak, żeby istniejące rezerwacje wypadły poza układ miejsc
            used = Reservation.objects.filter(screening__hall=self.instance).aggregate(
                r=Max("seat_row"), c=Max("seat_col"))
            if (used["r"] or 0) > rows or (used["c"] or 0) > cols:
                raise ValidationError(
                    f"Nie można zmniejszyć sali: istnieją rezerwacje do rzędu {used['r']} "
                    f"i miejsca {used['c']}."
                )
        return data


@admin.register(Hall)
class HallAdmin(admin.ModelAdmin):
    form = HallForm
    list_display = ("name", "seat_rows", "seat_cols", "seats_total")
    search_fields = ("name",)

    @admin.display(description="Liczba miejsc")
    def seats_total(self, obj):
        return obj.seat_rows * obj.seat_cols


@admin.register(Screening)
class ScreeningAdmin(admin.ModelAdmin):
    list_display = ("movie", "starts_at", "hall")
    list_filter = ("movie", "hall")
    date_hierarchy = "starts_at"


@admin.register(Reservation)
class ReservationAdmin(admin.ModelAdmin):
    # Kolumny: user | seat_row | seat_col | film | data
    list_display = ("user", "seat_row", "seat_col", "movie", "screening_date")
    list_select_related = ("user", "screening__movie")  # jedno zapytanie zamiast N+1
    list_filter = ("screening__movie", ("screening__starts_at", admin.DateFieldListFilter))
    search_fields = ("user__username", "screening__movie__title")
    ordering = ("-screening__starts_at", "seat_row", "seat_col")

    @admin.display(description="Film", ordering="screening__movie__title")
    def movie(self, obj):
        return obj.screening.movie.title

    @admin.display(description="Data seansu", ordering="screening__starts_at")
    def screening_date(self, obj):
        return timezone.localtime(obj.screening.starts_at).strftime("%d.%m.%Y %H:%M")


@admin.register(Rating)
class RatingAdmin(admin.ModelAdmin):
    list_display = ("user", "movie", "stars")
    list_filter = ("movie", "stars")
    search_fields = ("user__username", "movie__title")


@admin.register(Comment)
class CommentAdmin(admin.ModelAdmin):
    list_display = ("user", "movie", "short_body", "created_at")
    list_filter = ("movie", "user")
    search_fields = ("user__username", "movie__title", "body")

    # Komentarze użytkowników tylko przeglądamy i usuwamy (moderacja), nie piszemy ani nie edytujemy
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    @admin.display(description="Treść")
    def short_body(self, obj):
        return obj.body[:60]


@admin.register(UserSession)
class UserSessionAdmin(admin.ModelAdmin):
    """Monitoring sesji (tylko dla administratora: pracownik nie ma tych uprawnień)."""
    list_display = ("user", "ip", "user_agent", "created_at", "last_activity", "is_active")
    list_filter = ("user",)
    search_fields = ("user__username", "ip")
    actions = ["end_sessions"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def get_actions(self, request):
        actions = super().get_actions(request)
        actions.pop("delete_selected", None)   # usuwamy tylko przez akcję, która kończy też sesję Django
        return actions

    @admin.display(boolean=True, description="Aktywna")
    def is_active(self, obj):
        return Session.objects.filter(session_key=obj.session_key, expire_date__gt=timezone.now()).exists()

    @admin.action(description="Zakończ wybrane sesje (wyloguj użytkowników)")
    def end_sessions(self, request, queryset):
        keys = list(queryset.values_list("session_key", flat=True))
        Session.objects.filter(session_key__in=keys).delete()
        count = queryset.count()
        queryset.delete()
        self.message_user(request, f"Zakończono sesji: {count}.")


class EmployeeCreationForm(AdminUserCreationForm):
    """Tworzenie pracownika: login, e-mail i hasło (walidowane tymi samymi regułami co rejestracja)."""
    class Meta(AdminUserCreationForm.Meta):
        model = Employee
        fields = ("username", "email")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["email"].required = True


@admin.register(Employee)
class EmployeeAdmin(UserAdmin):
    """Konta pracowników kina. Widoczne tylko dla administratora (superusera).

    Flagi ustawia kod, nie formularz: is_staff=True, is_superuser=False i grupa „Pracownik kina”,
    więc z tej sekcji nie da się utworzyć administratora ani nadać dodatkowych uprawnień.
    """
    add_form = EmployeeCreationForm
    add_fieldsets = ((None, {"classes": ("wide",), "fields": ("username", "email", "usable_password", "password1", "password2")}),)
    fieldsets = (
        (None, {"fields": ("username", "password")}),
        ("Dane", {"fields": ("email", "first_name", "last_name")}),
        ("Stan konta", {"fields": ("is_active", "last_login", "date_joined")}),
    )
    readonly_fields = ("last_login", "date_joined")
    list_display = ("username", "email", "is_active", "last_login")
    list_filter = ("is_active",)
    search_fields = ("username", "email")
    ordering = ("username",)

    def get_queryset(self, request):
        return super().get_queryset(request).filter(groups__name=EMPLOYEE_GROUP, is_superuser=False)

    # Tylko administrator (superuser) zarządza kontami pracowników
    def has_module_permission(self, request):
        return request.user.is_active and request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return request.user.is_active and request.user.is_superuser

    has_add_permission = has_change_permission = has_delete_permission = has_view_permission

    def save_model(self, request, obj, form, change):
        obj.is_staff = True
        obj.is_superuser = False
        super().save_model(request, obj, form, change)
        group, _ = Group.objects.get_or_create(name=EMPLOYEE_GROUP)
        if not group.permissions.exists():
            ensure_employee_group(sender=None)
        obj.groups.add(group)
