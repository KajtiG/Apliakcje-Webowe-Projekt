"""Walidacja i oczyszczanie obrazków dołączanych do komentarzy."""
import uuid
from io import BytesIO

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from PIL import Image

MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_IMAGE_PIXELS = 25_000_000          # ochrona przed "bombą dekompresyjną"
ALLOWED_FORMATS = {"JPEG": "jpg", "PNG": "png"}
IMAGE_ERROR = "Obrazek musi być plikiem JPEG lub PNG o rozmiarze do 5 MB."


def sanitize_image(f):
    """Sprawdza plik i zwraca jego czystą kopię pod losową nazwą.

    - rozmiar i liczba pikseli są ograniczone,
    - format sprawdzany po zawartości (nie po rozszerzeniu), tylko JPEG/PNG (bez SVG/HTML),
    - ponowne zapisanie obrazu usuwa metadane (EXIF z lokalizacją GPS itp.),
    - nazwa pliku to losowy UUID, więc nazwa od użytkownika nigdy nie trafia do storage.
    """
    if f.size > MAX_IMAGE_BYTES:
        raise ValidationError(IMAGE_ERROR)
    try:
        with Image.open(f) as im:
            fmt = im.format
            if fmt not in ALLOWED_FORMATS or im.width * im.height > MAX_IMAGE_PIXELS:
                raise ValidationError(IMAGE_ERROR)
            im.load()
            out = BytesIO()
            if fmt == "JPEG":
                im.save(out, format="JPEG", quality=90, optimize=True)
            else:
                im.save(out, format="PNG", optimize=True)
    except ValidationError:
        raise
    except Exception:
        raise ValidationError(IMAGE_ERROR)
    return ContentFile(out.getvalue(), name=f"{uuid.uuid4().hex}.{ALLOWED_FORMATS[fmt]}")
