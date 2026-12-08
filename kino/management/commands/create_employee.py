import getpass

from django.contrib.auth.models import Group, User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from kino.apps import EMPLOYEE_GROUP, ensure_employee_group


class Command(BaseCommand):
    help = ("Tworzy konto pracownika kina (panel /admin/: filmy, seanse, sale, komentarze; "
            "bez zarządzania kontami).")

    def add_arguments(self, parser):
        parser.add_argument("--username", required=True)
        parser.add_argument("--email", required=True)
        parser.add_argument("--password", help="Tylko do testów. Bez tej opcji hasło zostanie zapytane.")

    def handle(self, *args, **opts):
        username, email = opts["username"].strip(), opts["email"].strip().lower()
        if User.objects.filter(username__iexact=username).exists():
            raise CommandError(f"Użytkownik {username!r} już istnieje.")

        password = opts["password"]
        if not password:
            password = getpass.getpass("Hasło: ")
            if password != getpass.getpass("Powtórz hasło: "):
                raise CommandError("Hasła się różnią.")
        try:
            validate_password(password, user=User(username=username, email=email))
        except ValidationError as e:
            raise CommandError("; ".join(e.messages))

        if not Group.objects.filter(name=EMPLOYEE_GROUP).exists():
            ensure_employee_group(sender=None)
        user = User.objects.create_user(username=username, email=email, password=password,
                                        is_staff=True, is_superuser=False)
        user.groups.add(Group.objects.get(name=EMPLOYEE_GROUP))
        self.stdout.write(self.style.SUCCESS(f"Utworzono pracownika {username!r} (grupa „{EMPLOYEE_GROUP}”)."))
