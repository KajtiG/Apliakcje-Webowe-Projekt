# Polityka bezpieczeństwa

Dokument opisuje, jak zgłaszać podatności w aplikacji „Absolute Cinema” i w jakim czasie
usuwamy podatności w zależnościach. Realizuje wymagania OWASP ASVS 5.0 V15.1.1
(udokumentowane terminy usuwania podatności) i V15.2.1 (przestrzeganie tych terminów).

## Wspierane wersje

| Wersja | Wsparcie |
| --- | --- |
| Gałąź `main` (wdrożona na Azure: absolutecinema.cloud) | Tak |
| Gałąź `dev` i gałęzie funkcjonalne | Poprawki trafiają tu najpierw, ale nie są wdrażane |

## Zgłaszanie podatności

Nie zgłaszaj podatności w publicznym issue. Użyj prywatnego zgłoszenia na GitHubie:
zakładka **Security → Report a vulnerability** w tym repozytorium.

Podaj w zgłoszeniu:
- opis problemu i jego możliwe skutki,
- kroki do odtworzenia (adres, dane wejściowe, zrzuty ekranu),
- wersję lub commit, którego dotyczy.

Potwierdzamy otrzymanie zgłoszenia w ciągu **3 dni roboczych**, a ocenę ważności
podajemy w ciągu **7 dni**. Poprawkę wdrażamy w terminach z tabeli poniżej.

## Terminy usuwania podatności

Ważność oceniamy według CVSS (z GitHub Advisory, NVD albo raportu Trivy / pip-audit).
Termin liczymy od dnia, w którym podatność jest nam znana **i** dostępna jest poprawka
(nowa wersja biblioteki, obrazu lub zmiana w naszym kodzie).

| Ważność | CVSS | Termin wdrożenia na produkcję |
| --- | --- | --- |
| Krytyczna | 9.0–10.0 | do **7 dni** |
| Wysoka | 7.0–8.9 | do **30 dni** |
| Średnia | 4.0–6.9 | najbliższe wydanie, nie później niż **90 dni** |
| Niska | 0.1–3.9 | najbliższe wydanie, nie później niż **180 dni** |

Te same terminy obowiązują dla podatności w naszym kodzie, w zależnościach Pythona,
w obrazie bazowym `python:3.13-slim` i w akcjach GitHub Actions.

### Gdy nie ma jeszcze poprawki

1. Oceniamy, czy podatny fragment jest w ogóle używany w aplikacji.
2. Jeśli tak, wprowadzamy obejście (np. wyłączenie funkcji, reguła WAF na Application
   Gateway, walidacja danych wejściowych) i zapisujemy je w issue z etykietą `security`.
3. Termin z tabeli zaczyna biec w dniu publikacji poprawki.

### Akceptacja ryzyka (wyjątki)

Podatność można świadomie pozostawić tylko wtedy, gdy nie dotyczy aplikacji (np. podatna
funkcja biblioteki nie jest używana). Decyzję zapisujemy w alercie Dependabota
(„Dismiss” z uzasadnieniem) albo w issue z etykietą `security`. Wpis musi zawierać:
uzasadnienie, osobę odpowiedzialną i datę ponownego przeglądu (maks. 90 dni).

## Jak wykrywamy podatności

| Narzędzie | Co sprawdza | Kiedy |
| --- | --- | --- |
| Dependabot alerts | znane podatności w zależnościach (GitHub Advisory) | na bieżąco |
| Dependabot version updates (`.github/dependabot.yml`) | nowe wersje: pip, Docker, docker-compose, GitHub Actions | co tydzień, poniedziałek |
| `pip-audit` (workflow `ci.yml`) | podatności w `requirements.txt` | każdy PR i push na `dev` |
| Trivy (workflow `security.yml`) | zależności, obraz Dockera, sekrety, konfiguracja; blokuje HIGH/CRITICAL z dostępną poprawką | każdy PR do `dev` i `main` |

## Zarządzanie zależnościami Pythona

Wszystkie zależności, także pośrednie, są przypięte do konkretnych wersji z hashami SHA-256
w `requirements.txt`. `pip` instaluje wtedy tylko dokładnie te pliki, które zweryfikowaliśmy,
co chroni przed podmienioną paczką w repozytorium PyPI.

- **Zależności bezpośrednie** dopisujemy lub zmieniamy w `requirements.in`.
- **`requirements.txt` nie edytujemy ręcznie.** Generujemy go poleceniem:

  ```bash
  pip install pip-tools
  pip-compile --generate-hashes --allow-unsafe --strip-extras --no-emit-index-url requirements.in -o requirements.txt
  ```

- Aktualizacja jednej paczki (np. po alercie bezpieczeństwa):

  ```bash
  pip-compile --generate-hashes --allow-unsafe --strip-extras --no-emit-index-url --upgrade-package django requirements.in -o requirements.txt
  ```

- Każda zmiana zależności idzie przez PR do `dev`, a CI (testy, `pip-audit`, Trivy) musi przejść
  przed scaleniem.
