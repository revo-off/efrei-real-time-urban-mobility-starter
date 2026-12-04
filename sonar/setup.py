"""Configure SonarQube de façon reproductible : mot de passe admin, projet, Quality Gate, jeton.

Usage (SonarQube démarré, voir docker-compose.sonar.yml) :
    python sonar/setup.py

Idempotent : on peut le relancer ; il réconcilie les conditions du Quality Gate avec la liste
GATE_CONDITIONS ci-dessous. Le jeton d'analyse est écrit dans .env (ignoré par Git) sous SONAR_TOKEN.
Aucune dépendance (bibliothèque standard uniquement).
"""
from __future__ import annotations

import base64
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = ROOT / ".env"
PROJECT_KEY = "urban-mobility"
PROJECT_NAME = "Urban Mobility Intelligence"
GATE_NAME = "Urban Mobility"
TOKEN_NAME = "ci-urban-mobility"

# Conditions BLOQUANTES du Quality Gate, sur l'ensemble du code (« Overall Code »).
# op : GT = erreur si la valeur est supérieure au seuil, LT = erreur si elle est inférieure.
# Les notes sont numériques : 1 = A, 2 = B, ... donc « > 1 » signifie « pire que A ».
GATE_CONDITIONS = {
    "coverage": ("LT", "80"),                    # couverture >= 80 %
    "duplicated_lines_density": ("GT", "3"),     # duplication < 3 %
    "reliability_rating": ("GT", "1"),           # bugs : note A exigée
    "security_rating": ("GT", "1"),              # vulnérabilités : note A exigée
    "sqale_rating": ("GT", "1"),                 # maintenabilité (code smells) : note A exigée
    "security_hotspots_reviewed": ("LT", "100"),  # 100 % des hotspots de sécurité relus
}


def load_env() -> dict[str, str]:
    values: dict[str, str] = {}
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            if line.strip() and not line.lstrip().startswith("#") and "=" in line:
                key, _, value = line.partition("=")
                values[key.strip()] = value.strip().strip('"').strip("'")
    return {**values, **{k: v for k, v in os.environ.items() if k.startswith("SONAR_")}}


class Sonar:
    def __init__(self, base_url: str, login: str, password: str):
        self.base = base_url.rstrip("/")
        self.auth = base64.b64encode(f"{login}:{password}".encode()).decode()

    def call(self, method: str, path: str, **params: str) -> dict:
        data = urllib.parse.urlencode(params).encode() if method == "POST" else None
        url = f"{self.base}{path}" + (f"?{urllib.parse.urlencode(params)}" if method == "GET" and params else "")
        request = urllib.request.Request(url, data=data, method=method,
                                         headers={"Authorization": f"Basic {self.auth}"})
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                body = response.read().decode()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode(errors="replace")
            raise SonarError(exc.code, f"{method} {path} -> {exc.code} {detail[:300]}") from exc
        return json.loads(body) if body else {}


class SonarError(RuntimeError):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def wait_until_up(base_url: str, timeout: int = 300) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"{base_url}/api/system/status", timeout=5) as response:
                if json.loads(response.read()).get("status") == "UP":
                    return
        except (urllib.error.URLError, OSError, ValueError):
            pass
        print("  ... SonarQube démarre", flush=True)
        time.sleep(10)
    sys.exit(f"SonarQube ne répond pas sur {base_url} après {timeout} s.")


def authenticate(base_url: str, admin_password: str) -> Sonar:
    """Se connecte avec le mot de passe voulu ; sinon change admin/admin (premier démarrage)."""
    sonar = Sonar(base_url, "admin", admin_password)
    try:
        valid = bool(sonar.call("GET", "/api/authentication/validate").get("valid"))
    except SonarError:
        valid = False
    if valid:
        return sonar
    default = Sonar(base_url, "admin", "admin")
    try:
        default.call("POST", "/api/users/change_password", login="admin", password=admin_password,
                     previousPassword="admin")
    except SonarError as exc:
        sys.exit(f"Connexion impossible : SONAR_ADMIN_PASSWORD est incorrect (ou trop faible) : {exc}")
    print("  mot de passe admin initial remplacé par SONAR_ADMIN_PASSWORD")
    return Sonar(base_url, "admin", admin_password)


def ensure_project(sonar: Sonar) -> None:
    try:
        sonar.call("POST", "/api/projects/create", name=PROJECT_NAME, project=PROJECT_KEY)
        print(f"  projet créé : {PROJECT_KEY}")
    except SonarError as exc:
        if exc.status != 400:
            raise
        print(f"  projet déjà présent : {PROJECT_KEY}")


def ensure_quality_gate(sonar: Sonar) -> None:
    try:
        sonar.call("POST", "/api/qualitygates/create", name=GATE_NAME)
        print(f"  Quality Gate créé : {GATE_NAME}")
    except SonarError as exc:
        if exc.status != 400:
            raise
    existing = sonar.call("GET", "/api/qualitygates/show", name=GATE_NAME).get("conditions", [])
    for condition in existing:
        wanted = GATE_CONDITIONS.get(condition["metric"])
        if wanted != (condition["op"], str(condition["error"])):
            sonar.call("POST", "/api/qualitygates/delete_condition", id=str(condition["id"]))
    present = {c["metric"] for c in existing if GATE_CONDITIONS.get(c["metric"]) == (c["op"], str(c["error"]))}
    for metric, (op, threshold) in GATE_CONDITIONS.items():
        if metric not in present:
            sonar.call("POST", "/api/qualitygates/create_condition", gateName=GATE_NAME,
                       metric=metric, op=op, error=threshold)
    sonar.call("POST", "/api/qualitygates/select", gateName=GATE_NAME, projectKey=PROJECT_KEY)
    print(f"  conditions du Quality Gate : {', '.join(f'{m} {o} {v}' for m, (o, v) in GATE_CONDITIONS.items())}")


def generate_token(sonar: Sonar) -> str:
    try:
        sonar.call("POST", "/api/user_tokens/revoke", name=TOKEN_NAME)
    except SonarError:
        pass
    return sonar.call("POST", "/api/user_tokens/generate", name=TOKEN_NAME, type="GLOBAL_ANALYSIS_TOKEN")["token"]


def save_token(token: str) -> None:
    lines = ENV_FILE.read_text(encoding="utf-8").splitlines() if ENV_FILE.exists() else []
    lines = [line for line in lines if not line.startswith("SONAR_TOKEN=")]
    lines.append(f"SONAR_TOKEN={token}")
    ENV_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    env = load_env()
    base_url = env.get("SONAR_HOST_URL", "http://localhost:9000")
    password = env.get("SONAR_ADMIN_PASSWORD")
    if not password or password == "change_me":
        sys.exit("Définir SONAR_ADMIN_PASSWORD (12 caractères minimum) dans .env avant de lancer ce script.")
    print(f"SonarQube : {base_url}")
    wait_until_up(base_url)
    sonar = authenticate(base_url, password)
    ensure_project(sonar)
    ensure_quality_gate(sonar)
    save_token(generate_token(sonar))
    print(f"  jeton d'analyse enregistré dans {ENV_FILE.name} (SONAR_TOKEN)")
    print(f"Terminé. Interface : {base_url}  (login : admin)")


if __name__ == "__main__":
    main()
