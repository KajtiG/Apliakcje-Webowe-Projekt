"""
PLIK DEMONSTRACYJNY – celowo podatny kod do pokazania, że pipeline go zatrzymuje.
Wrzuć go na osobną gałąź i otwórz PR do dev -> Secrets i SAST powinny być czerwone.
NIE MERGUJ.
"""
import sqlite3
import subprocess

# [Secrets / gitleaks + trivy secret] zahardkodowany klucz API
api_key = "9f8e7d6c5b4a39281706f5e4d3c2b1a0"


def find_user(username):
    conn = sqlite3.connect("app.db")
    # [SAST / Bandit B608, Semgrep] SQL Injection – sklejanie zapytania ze stringa
    query = "SELECT * FROM users WHERE name = '" + username + "'"
    return conn.execute(query).fetchall()


def ping(host):
    # [SAST / Bandit B602, Semgrep] Command Injection – shell=True z danymi użytkownika
    return subprocess.check_output("ping -c 1 " + host, shell=True)


def calc(expr):
    # [SAST / Bandit B307] eval na danych wejściowych
    return eval(expr)
