"""Sala jako osobny model.

Dotychczas Screening miał tekstowe pole `hall` oraz `seat_rows`/`seat_cols`.
Migracja tworzy Hall z unikalnych trójek (nazwa, rzędy, kolumny) istniejących seansów,
podpina seanse pod nowe sale i dopiero potem usuwa stare pola, więc dane nie przepadają.
"""
import django.core.validators
import django.db.models.deletion
from django.db import migrations, models


def screenings_to_halls(apps, schema_editor):
    Hall = apps.get_model("kino", "Hall")
    Screening = apps.get_model("kino", "Screening")
    cache = {}
    names_taken = set()
    for s in Screening.objects.all().order_by("id"):
        key = (s.hall, s.seat_rows, s.seat_cols)
        if key not in cache:
            name = s.hall or "Sala"
            if name in names_taken:   # ta sama nazwa, inny układ miejsc -> rozróżniamy wymiarami
                name = f"{name} ({s.seat_rows}x{s.seat_cols})"
            rows = min(max(s.seat_rows, 1), 30)
            cols = min(max(s.seat_cols, 1), 40)
            cache[key] = Hall.objects.create(name=name[:100], seat_rows=rows, seat_cols=cols)
            names_taken.add(name)
        s.hall_obj = cache[key]
        s.save(update_fields=["hall_obj"])


class Migration(migrations.Migration):

    dependencies = [
        ("kino", "0002_comment_image_alter_rating_stars"),
    ]

    operations = [
        migrations.CreateModel(
            name="Hall",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=100, unique=True)),
                ("seat_rows", models.PositiveSmallIntegerField(validators=[
                    django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(30)])),
                ("seat_cols", models.PositiveSmallIntegerField(validators=[
                    django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(40)])),
            ],
        ),
        migrations.AddField(
            model_name="screening",
            name="hall_obj",
            field=models.ForeignKey(null=True, on_delete=django.db.models.deletion.PROTECT,
                                    related_name="+", to="kino.hall"),
        ),
        migrations.RunPython(screenings_to_halls, migrations.RunPython.noop),
        migrations.RemoveField(model_name="screening", name="hall"),
        migrations.RemoveField(model_name="screening", name="seat_rows"),
        migrations.RemoveField(model_name="screening", name="seat_cols"),
        migrations.RenameField(model_name="screening", old_name="hall_obj", new_name="hall"),
        migrations.AlterField(
            model_name="screening",
            name="hall",
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                                    related_name="screenings", to="kino.hall"),
        ),
    ]
