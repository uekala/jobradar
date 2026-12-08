"""Einstiegspunkt der HTTP-Anwendung und API des eigenständigen Jobradar."""
from __future__ import annotations

import asyncio
import base64
import hmac
import json
import logging
import os
import threading
import time
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any, Literal
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from .automation import last_scheduled_date, load_options, search_loop
from .backup import (
    BackupError,
    create_backup,
    ensure_recent_backup,
    list_backups,
    prune_backups,
    remove_stale_partials,
    verify_backup,
)
from .database import connect, database_is_ready, database_path, initialize_database
from .importer import imported_details, run_import
from .pairing import (
    PAYLOAD_TYPE,
    PAYLOAD_VERSION,
    create_device,
    device_for_token,
    new_pairing_secret,
    normalize_server_url,
    redeem_pairing_secret,
)
from .scoring import evaluate_vacancy, evaluate_vacancy_detailed
from .sources.arbeitsagentur import search_vacancies as search_arbeitsagentur
from .sources.bund import search_vacancies as search_bund
from .sources.karriere_nrw import search_vacancies

JobStatus = Literal["neu", "gemerkt", "beworben", "absage", "verworfen"]


def now_iso() -> str:
    return datetime.now(UTC).isoformat()


_LOGGER = logging.getLogger("jobradar")
if not _LOGGER.handlers:
    # uvicorn richtet nur seine eigenen Logger ein; ohne das kämen INFO-Meldungen
    # wie "Backup angelegt" nie im Add-on-Log an.
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(levelname)s:     %(message)s"))
    _LOGGER.addHandler(_handler)
    _LOGGER.setLevel(logging.INFO)


DEFAULT_BACKUP_CHECK_SECONDS = 3600.0


def backup_check_interval() -> float:
    """Sekunden zwischen den Prüfungen, ob das tägliche Backup fällig ist."""
    raw = os.environ.get("JOBRADAR_BACKUP_CHECK_SECONDS")
    if not raw:
        return DEFAULT_BACKUP_CHECK_SECONDS
    try:
        value = float(raw)
    except ValueError:
        value = 0.0
    if value <= 0:
        _LOGGER.warning(
            "JOBRADAR_BACKUP_CHECK_SECONDS=%r ist ungültig; nutze %s Sekunden",
            raw,
            int(DEFAULT_BACKUP_CHECK_SECONDS),
        )
        return DEFAULT_BACKUP_CHECK_SECONDS
    return value


def run_scheduled_backup() -> None:
    """Legt das tägliche Backup an, wenn es fällig ist. Wirft nie."""
    try:
        created = ensure_recent_backup()
        if created is not None:
            _LOGGER.info("Backup angelegt: %s", created.name)
    except Exception as err:  # ein gescheitertes Backup hält den Dienst nicht an
        # Der Dienst läuft weiter; die nächste Prüfung versucht es erneut.
        _LOGGER.error("Tägliches Backup fehlgeschlagen: %s", err)


async def backup_loop(stop: asyncio.Event, interval: float) -> None:
    """Prüft alle ``interval`` Sekunden, ob das tägliche Backup fällig ist.

    Das Add-on läuft meist wochenlang ohne Neustart, eine Prüfung nur beim
    Start ergäbe also keine täglichen Backups. Ein laufendes Backup wird nie
    abgebrochen: Beim Herunterfahren wird ``stop`` gesetzt und gewartet, bis
    die aktuelle Kopie fertig ist.
    """
    while True:
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval)
            return
        except TimeoutError:
            pass
        await asyncio.to_thread(run_scheduled_backup)


@asynccontextmanager
async def lifespan(app: FastAPI):
    initialize_database()
    apply_setup_file()
    if not os.environ.get("SUPERVISOR_TOKEN") and not web_password():
        _LOGGER.warning(
            "Eigenständiger Betrieb ohne JOBRADAR_WEB_PASSWORD: Die Oberfläche ist für jeden offen, der den Port erreicht"
        )
    for leftover in remove_stale_partials():
        _LOGGER.warning("Unvollständiges Backup entfernt: %s", leftover.name)
    # Erste Prüfung, bevor die App Anfragen bedient, wie bisher.
    await asyncio.to_thread(run_scheduled_backup)
    stop = asyncio.Event()
    task = asyncio.create_task(backup_loop(stop, backup_check_interval()))
    options = load_options()
    app.state.options = options
    search_task = None
    if options["search_time"]:
        _LOGGER.info(
            "Täglicher Suchlauf ab %s Uhr, Benachrichtigung: %s",
            options["search_time"], options["notify_service"] or "aus",
        )
        search_task = asyncio.create_task(search_loop(stop, perform_search_run, options))
    try:
        yield
    finally:
        # Home Assistant stoppt die App für ein Cold-Backup (SIGTERM). Eine
        # laufende Backup-Kopie wird fertig, dann endet der Dienst; offen bleibt
        # keine Datenbankverbindung, weil jede Anfrage ihre eigene kurze nutzt.
        stop.set()
        await task
        if search_task is not None:
            await search_task
        _LOGGER.info("Jobradar beendet, Datenbank geschlossen")


app = FastAPI(
    title="Jobradar",
    version="0.9.0",
    description="Lokaler, KI-unabhängiger Jobradar für Home Assistant",
    lifespan=lifespan,
)
# Oberfläche und Listen werden komprimiert übertragen (die Seite schrumpft auf rund ein Viertel).
app.add_middleware(GZipMiddleware, minimum_size=1024)

# ---------- Anmeldung im eigenständigen Betrieb ----------
# Als Home-Assistant-App meldet Home Assistant an (Ingress). Läuft Jobradar als gewöhnlicher
# Container, schützt JOBRADAR_WEB_PASSWORD die Oberfläche und die API per HTTP Basic.
LOGIN_LIMIT = 5
LOGIN_WINDOW = 300.0
_LOGIN_FAILURES: dict[str, list[float]] = {}


def web_password() -> str:
    """Passwort der Oberfläche im eigenständigen Betrieb; leer heißt: keine eigene Anmeldung."""
    if os.environ.get("SUPERVISOR_TOKEN"):
        return ""
    return os.environ.get("JOBRADAR_WEB_PASSWORD", "")


def _basic_credentials(header: str | None) -> tuple[str, str]:
    kind, _, value = (header or "").partition(" ")
    if kind.lower() != "basic":
        return "", ""
    try:
        user, _, password = base64.b64decode(value.strip(), validate=True).decode("utf-8").partition(":")
    except ValueError:
        return "", ""
    return user, password


def _bearer_token(header: str | None) -> str:
    kind, _, value = (header or "").partition(" ")
    return value.strip() if kind.lower() == "bearer" else ""


def _note_login_failure(peer: str, recent: list[float], now: float) -> None:
    if len(_LOGIN_FAILURES) > 1000:
        _LOGIN_FAILURES.clear()
    _LOGIN_FAILURES[peer] = [*recent, now]


def _same_origin(request: Request) -> bool:
    """Schreibende Anfragen nur von der eigenen Seite, nicht von fremden Seiten im selben Browser."""
    site = request.headers.get("sec-fetch-site", "").lower()
    if site and site not in ("same-origin", "none"):
        return False
    origin = request.headers.get("origin")
    if origin is None:
        return True
    return urlsplit(origin).netloc.lower() == request.headers.get("host", "").lower()


@app.middleware("http")
async def web_login(request: Request, call_next):
    password = web_password()
    # /api/health bleibt offen, damit Container-Prüfungen und Überwachung ohne Passwort auskommen.
    if not password or request.url.path == "/api/health":
        return await call_next(request)
    peer = request.client.host if request.client else ""
    now = time.monotonic()
    recent = [stamp for stamp in _LOGIN_FAILURES.get(peer, []) if now - stamp < LOGIN_WINDOW]
    if len(recent) >= LOGIN_LIMIT:
        return JSONResponse(
            {"detail": "Zu viele Anmeldeversuche. Bitte fünf Minuten warten."},
            status_code=429, headers={"Retry-After": str(int(LOGIN_WINDOW))},
        )
    if request.method not in ("GET", "HEAD", "OPTIONS") and not _same_origin(request):
        return JSONResponse({"detail": "Anfrage von einer fremden Seite abgelehnt."}, status_code=403)
    # Die Handy-App löst hier ihren Kopplungscode ein; sie hat noch keine Anmeldung.
    if request.url.path == "/api/pair" and request.method == "POST":
        request.state.login_recent = recent
        return await call_next(request)
    bearer = _bearer_token(request.headers.get("authorization"))
    if bearer:
        # Gekoppeltes Handy: eigenes Token statt des Passworts der Oberfläche.
        with connect() as db:
            device_id = device_for_token(db, bearer, now_iso())
        if device_id is None:
            _note_login_failure(peer, recent, now)
            return JSONResponse({"detail": "Dieses Handy ist nicht mehr gekoppelt."}, status_code=401)
        request.state.device_id = device_id
        return await call_next(request)
    user, given = _basic_credentials(request.headers.get("authorization"))
    expected_user = os.environ.get("JOBRADAR_WEB_USER", "").strip() or "jobradar"
    user_ok = hmac.compare_digest(user.encode(), expected_user.encode())
    password_ok = hmac.compare_digest(given.encode(), password.encode())
    if user_ok and password_ok:
        return await call_next(request)
    if user or given:
        _note_login_failure(peer, recent, now)
    return JSONResponse(
        {"detail": "Anmeldung erforderlich."}, status_code=401,
        headers={"WWW-Authenticate": 'Basic realm="Jobradar", charset="UTF-8"'},
    )


class JobCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=500)
    company: str | None = None
    location: str | None = None
    url: str | None = None
    source: str | None = None
    description: str | None = None
    salary_min: float | None = Field(default=None, ge=0)
    salary_max: float | None = Field(default=None, ge=0)
    remote_type: str | None = None
    score: int | None = Field(default=None, ge=0, le=100)
    published_at: str | None = None


class JobPatch(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    status: JobStatus | None = None
    notes: str | None = Field(default=None, max_length=10000)
    score: int | None = Field(default=None, ge=0, le=100)


class ProfileUpdate(BaseModel):
    data: dict[str, Any]


class RuleUpdate(BaseModel):
    data: dict[str, Any]


@app.get("/", response_class=HTMLResponse)
def dashboard() -> str:
    return r"""<!doctype html>
<html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="theme-color" content="#101827"><title>Jobradar</title><link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'%3E%3Cdefs%3E%3ClinearGradient id='g' x1='0' y1='0' x2='1' y2='1'%3E%3Cstop offset='0' stop-color='%2376b4ff'/%3E%3Cstop offset='1' stop-color='%236ce0ba'/%3E%3C/linearGradient%3E%3C/defs%3E%3Crect width='64' height='64' rx='18' fill='url(%23g)'/%3E%3Ccircle cx='28' cy='28' r='11' fill='none' stroke='%23071522' stroke-width='6'/%3E%3Cpath d='M36 36l11 11' stroke='%23071522' stroke-width='7' stroke-linecap='round'/%3E%3C/svg%3E">
<style>
:root{color-scheme:dark;--bg:#0b1220;--panel:#121d2e;--line:#26364d;--text:#edf3fb;--muted:#91a2b8;--accent:#73a7ff;--green:#55d6a1}
*{box-sizing:border-box}body{margin:0;background:radial-gradient(ellipse at 80% -15%,#1c3656 0,transparent 42%),var(--bg);color:var(--text);font:15px/1.5 Inter,system-ui,sans-serif}.shell{max-width:1440px;margin:auto;padding:28px 34px 60px}.top,.welcome,.panel-head,.job,.dialog-head,.actions{display:flex;align-items:center;justify-content:space-between;gap:14px}.top{flex-wrap:wrap}.brand{display:flex;align-items:center;gap:13px;flex:1 1 180px;min-width:0}.logo{width:42px;height:42px;border-radius:14px;background:linear-gradient(135deg,#76b4ff,#6ce0ba);display:grid;place-items:center;color:#071522;font-size:23px;font-weight:900}.brand h1{font-size:21px;margin:0}.brand p,.welcome p{margin:1px 0 0;color:var(--muted);font-size:12px}.live{white-space:nowrap;flex:none;border:1px solid #285843;color:var(--green);background:#10291f;padding:7px 12px;border-radius:30px;font-size:12px}.welcome{margin:34px 0 22px;align-items:end}.welcome h2{font-size:clamp(25px,4vw,34px);letter-spacing:-1px;margin:0 0 5px}.welcome p{font-size:14px}.updated,.muted{color:var(--muted);font-size:12px}.stats{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:14px;margin-bottom:24px}.stat,.panel,.job{background:linear-gradient(145deg,rgba(24,39,59,.96),rgba(17,28,44,.96));border:1px solid var(--line);border-radius:17px}.stat{padding:17px 18px}.stat label{display:block;color:var(--muted);font-size:12px;margin-bottom:7px}.stat strong{font-size:28px}.stat small{display:block;color:var(--muted);font-size:11px}.content{display:grid;grid-template-columns:minmax(0,1fr) 300px;gap:18px}.panel{padding:19px}.panel h3{margin:0;font-size:16px}.filters{display:flex;gap:9px;flex-wrap:wrap;margin:16px 0}input,select,textarea{font:inherit;color:var(--text);background:#0d1726;border:1px solid var(--line);border-radius:10px;padding:10px 12px;outline:none;min-width:0}.filters input{flex:1;min-width:180px}.filters select{min-width:130px}@media(max-width:600px){.filters input,.filters #sort{flex:1 1 100%}.filters select{flex:1 1 0;min-width:0}}.jobs{display:grid;gap:10px}.job{padding:15px 16px;cursor:pointer}.job:hover{border-color:#5278a7}.job h4{margin:0 0 4px;font-size:15px}.company{color:#c0cee0;font-size:13px}.meta{display:flex;flex-wrap:wrap;gap:7px 13px;margin-top:10px;color:var(--muted);font-size:12px}.score{min-width:53px;text-align:center;padding:7px 9px;border-radius:11px;background:#193653;color:#9dc8ff;font-weight:750}.empty{padding:34px 12px;text-align:center;color:var(--muted);border:1px dashed var(--line);border-radius:13px}.side{display:grid;grid-template-columns:minmax(0,1fr);gap:14px;align-content:start}.content>*,.side>*,.job>div:first-child{min-width:0}.panel-head{flex-wrap:wrap}.job h4{overflow-wrap:anywhere}.side .panel{padding:17px}.status-list{display:grid;gap:11px;margin-top:15px}.status-row{display:flex;justify-content:space-between;color:var(--muted);font-size:13px}.status-row b{color:var(--text)}.runbox{font-size:13px;color:var(--muted);line-height:1.8;margin-top:12px}.runbox strong{color:var(--text)}.detail{position:fixed;inset:0;background:#050a12b8;display:none;align-items:center;justify-content:center;padding:18px;z-index:5}.detail.open{display:flex}.dialog{width:min(620px,100%);max-height:90vh;overflow:auto;background:#132034;border:1px solid #344963;border-radius:18px;padding:22px}.dialog h3{margin:0 0 5px;font-size:21px}.dialog .meta{margin:12px 0 18px}.dialog textarea,.dialog select{width:100%;margin:7px 0 14px}.dialog textarea{min-height:100px;resize:vertical}.dialog label{display:block;color:var(--muted);font-size:12px}.score-breakdown{margin:0 0 18px;padding:13px;border:1px solid var(--line);border-radius:12px;background:#0d1726}.score-breakdown>strong{display:block;font-size:13px;margin-bottom:10px}.score-breakdown-items{display:grid;gap:9px}.score-factor{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:2px 12px;font-size:12px}.score-factor b{font-variant-numeric:tabular-nums}.score-factor small{grid-column:1/-1;color:var(--muted);font-size:11px}.btn{border:1px solid var(--line);background:#1b2c43;color:var(--text);border-radius:10px;padding:9px 12px;cursor:pointer;font-weight:600}.btn.primary{background:#2863a8;border-color:#3679c6}.actions a{color:#9dc8ff;text-decoration:none;font-size:13px}
.job:focus-visible,.btn:focus-visible,input:focus-visible,select:focus-visible,textarea:focus-visible,a:focus-visible{outline:2px solid var(--accent);outline-offset:2px}.btn:disabled{opacity:.55;cursor:default}.live.warn{border-color:#6b4a1e;color:#ffc46b;background:#2a1d0c}.live.bad{border-color:#6b2a2a;color:#ff9b9b;background:#2a1010}.manual{color:#ffc46b}.status-row a{color:#9dc8ff}.empty .btn{margin-top:12px}.empty.first{text-align:left;padding:20px 18px}.empty.first strong{color:var(--text)}.empty.first ol{margin:12px 0 0;padding-left:20px;display:grid;gap:12px}.empty.first li span{display:block}.empty.first li.done{color:var(--green)}.empty.first .btn{margin-top:7px}#toast{position:fixed;left:50%;bottom:22px;transform:translateX(-50%) translateY(20px);background:#edf3fb;color:#0b1220;padding:10px 16px;border-radius:12px;font-size:14px;width:max-content;max-width:calc(100vw - 32px);opacity:0;pointer-events:none;transition:opacity .2s,transform .2s;z-index:10;box-shadow:0 8px 30px #0008}#toast.show{opacity:1;transform:translateX(-50%)}#toast.bad{background:#ffb4b4}#toast.act{pointer-events:auto}#toast .btn{margin-left:10px;padding:3px 10px;background:#0b1220;color:#edf3fb;border-color:#0b1220}@media(prefers-reduced-motion:reduce){#toast{transition:none}}
[hidden]{display:none!important}.views{display:flex;gap:6px;margin:0 0 18px;border-bottom:1px solid var(--line)}.views{overflow-x:auto;scrollbar-width:none}.views button{white-space:nowrap;flex:none;background:none;border:0;border-bottom:2px solid transparent;color:var(--muted);font:inherit;font-weight:600;padding:10px 14px;cursor:pointer;margin-bottom:-1px}.views button[aria-selected=true]{color:var(--text);border-bottom-color:var(--accent)}.views button:focus-visible{outline:2px solid var(--accent);outline-offset:-2px}.views .count{display:inline-block;min-width:20px;margin-left:6px;padding:0 6px;border-radius:999px;background:#1d2a3e;color:var(--muted);font-size:12px}
.quick{display:flex;flex-wrap:wrap;gap:6px;margin-top:10px}.quick .btn{padding:4px 10px;font-size:12px}
.pipeline{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:16px}.pipe-col h3{display:flex;justify-content:space-between;margin:0 0 10px}.pipe-card{background:#0f1828;border:1px solid var(--line);border-radius:14px;padding:12px 14px;margin-bottom:10px}.pipe-card h4{margin:0;font-size:15px}.pipe-card h4 a{color:var(--text);text-decoration:none}.pipe-card h4 a:hover{text-decoration:underline}.pipe-card .company{font-size:13px}.pipe-card .when{color:var(--muted);font-size:12px;margin-top:4px}.pipe-card .when.old{color:#ffc46b}
.setup{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px;align-items:start}
.history{margin:12px 0 4px;padding:0;list-style:none;font-size:13px;color:var(--muted)}.history li{padding:2px 0}.history b{color:var(--text);font-weight:600}
@media(max-width:400px){.views{gap:0}.views button{padding:10px 7px;font-size:14px}.views .count{margin-left:4px}}
@media(max-width:900px){.pipeline,.setup{grid-template-columns:minmax(0,1fr)}}
@media(max-width:900px){.content{grid-template-columns:minmax(0,1fr)}.side{grid-template-columns:repeat(2,minmax(0,1fr))}}@media(max-width:600px){.shell{padding:18px 14px 40px}.welcome{align-items:start;flex-direction:column}.stats{grid-template-columns:repeat(2,minmax(0,1fr));gap:9px}.stat{padding:14px}.stat strong{font-size:24px}.side{grid-template-columns:minmax(0,1fr)}.panel{padding:14px}.updated{display:none}}
</style></head><body><main class="shell">
<header class="top"><div class="brand"><div class="logo">⌕</div><div><h1>Jobradar</h1><p>Dein persönlicher IT-Karriere-Kompass</p></div></div><span class="live" id="live" role="status">● Verbinde …</span></header>
<section class="welcome"><div><h2 id="greeting">Hallo.</h2><p>Hier ist deine aktuelle Jobübersicht.</p></div><span class="updated" id="updated">Daten werden geladen …</span></section>
<section class="stats"><div class="stat"><label>Alle Stellen</label><strong id="total">–</strong><small>in deiner Jobdatenbank</small></div><div class="stat"><label>Neu</label><strong id="new">–</strong><small>noch nicht bearbeitet</small></div><div class="stat"><label>Gemerkte Stellen</label><strong id="saved">–</strong><small>interessante Möglichkeiten</small></div><div class="stat"><label>Ø Match-Score</label><strong id="average">–</strong><small>über alle bewerteten Stellen</small></div></section>
<nav class="views" role="tablist" aria-label="Ansicht"><button role="tab" id="tab-stellen" data-view="stellen" aria-selected="true" aria-controls="view-stellen">Stellen</button><button role="tab" id="tab-bewerbungen" data-view="bewerbungen" aria-selected="false" aria-controls="view-bewerbungen">Bewerbungen<span class="count" id="pipe-count">0</span></button><button role="tab" id="tab-einrichtung" data-view="einrichtung" aria-selected="false" aria-controls="view-einrichtung">Einrichtung</button></nav>
<section class="content" id="view-stellen" role="tabpanel" aria-labelledby="tab-stellen"><div class="panel"><div class="panel-head"><h3>Stellenangebote</h3><span class="muted" id="result-count">0 Treffer</span></div><div class="filters"><input id="search" type="search" aria-label="Stellen durchsuchen" placeholder="Position, Firma oder Ort …"><select id="status" aria-label="Nach Status filtern"><option value="">Alle Status</option><option value="neu">Neu</option><option value="gemerkt">Gemerkt</option><option value="beworben">Beworben</option><option value="absage">Absage</option><option value="verworfen">Verworfen</option></select><select id="minimum" aria-label="Mindest-Score"><option value="">Alle Scores</option><option value="55">Ab 55 Punkten</option><option value="70">Ab 70 Punkten</option><option value="85">Ab 85 Punkten</option></select><select id="sort" aria-label="Sortierung"><option value="score">Beste Treffer zuerst</option><option value="neu">Neueste zuerst</option><option value="gesehen">Zuletzt gesehen</option><option value="ort">Ort A–Z</option></select></div><div class="jobs" id="jobs"><div class="empty">Stellenangebote werden geladen …</div></div></div>
<aside class="side"><div class="panel"><div class="panel-head"><h3>Statusübersicht</h3></div><div class="status-list" id="status-list"></div></div><div class="panel"><div class="panel-head"><h3>Stellensuche</h3><button class="btn primary" id="run-search">Suche starten</button></div><div class="runbox" id="search-feedback">Starte einen manuellen Suchlauf über alle unterstützten, aktivierten Quellen.</div><div class="divider" style="height:1px;background:var(--line);margin:14px 0"></div><h3>Letzter Suchlauf</h3><div class="runbox" id="last-run">Noch keine Suchläufe erfasst.</div><div class="runbox" id="schedule-info"></div></div><div class="panel"><div class="panel-head"><h3>Einrichtung</h3><button class="btn" data-goto="einrichtung">Öffnen</button></div><p class="muted" style="margin:8px 0 0">Suchquellen, Suchprofil, Bewertungsregeln und Datenübernahme.</p></div></aside></section>
<section class="pipeline" id="view-bewerbungen" role="tabpanel" aria-labelledby="tab-bewerbungen" hidden><div class="panel pipe-col"><h3>Gemerkt <span class="muted" id="pipe-n-gemerkt">0</span></h3><div id="pipe-gemerkt"></div></div><div class="panel pipe-col"><h3>Beworben <span class="muted" id="pipe-n-beworben">0</span></h3><div id="pipe-beworben"></div></div><div class="panel pipe-col"><h3>Absage <span class="muted" id="pipe-n-absage">0</span></h3><div id="pipe-absage"></div></div></section>
<section class="setup" id="view-einrichtung" role="tabpanel" aria-labelledby="tab-einrichtung" hidden><div class="panel"><div class="panel-head"><h3>Suchprofil</h3><button class="btn primary" id="edit-profile">Bearbeiten</button></div><div class="runbox" id="profile-summary">Profil wird geladen …</div></div><div class="panel"><div class="panel-head"><h3>Suchquellen</h3><button class="btn" id="add-ba-source">Arbeitsagentur hinzufügen</button><button class="btn" id="add-karriere-source">Karriere.NRW hinzufügen</button><button class="btn" id="add-bund-source">service.bund.de hinzufügen</button><button class="btn primary" id="add-source">+ Eigene Quelle</button></div><div class="status-list" id="sources"><div class="muted">Quellen werden geladen …</div></div></div><div class="panel"><div class="panel-head"><h3>Bewertungsregeln</h3><button class="btn primary" id="add-rule">+ Regel</button></div><div class="status-list" id="rules"><div class="muted">Regeln werden geladen …</div></div><p class="muted" style="margin:12px 0 0">Regeln wirken beim nächsten Suchlauf auf den Match-Score.</p></div><div class="panel"><div class="panel-head"><h3>Datenübernahme</h3></div><p class="muted" style="margin:10px 0">Export des bisherigen Jobradars einlesen. Zuerst läuft ein Probelauf; übernommen wird erst nach Bestätigung.</p><input type="file" id="import-file" accept="application/json,.json" style="width:100%" aria-label="JSON-Datei zum Import"><label for="import-text" style="display:block;color:var(--muted);font-size:12px;margin-top:10px">Oder den kopierten Export hier einfügen</label><textarea id="import-text" spellcheck="false" placeholder="{ &quot;_export&quot;: … }" style="width:100%;min-height:70px;margin-top:6px"></textarea><label style="display:flex;align-items:center;gap:9px;margin:10px 0;color:var(--muted);font-size:12px"><input id="import-overwrite" type="checkbox" style="min-width:auto"> Vorhandenes Suchprofil ersetzen</label><div class="actions"><button class="btn" id="import-check">Probelauf</button><button class="btn primary" id="import-apply" disabled>Übernehmen</button></div><div class="runbox" id="import-result" aria-live="polite"></div></div><div class="panel" id="app-panel" hidden><div class="panel-head"><h3>Handy-App</h3><button class="btn primary" id="pair-open">Handy koppeln</button></div><div class="status-list" id="devices"><div class="muted">Geräte werden geladen …</div></div><p class="muted" style="margin:12px 0 0">Die Android-App zeigt Stellen und Bewerbungen und startet Suchläufe. Jedes Handy bekommt beim Koppeln ein eigenes Token, das sich hier wieder entziehen lässt.</p></div><div class="panel"><h3>Hinweis</h3><p class="muted">Arbeitsagentur, Karriere.NRW und service.bund.de lassen sich direkt über „… hinzufügen“ einrichten. Deine Suchbegriffe werden aus dem Suchprofil übernommen; alternativ kannst du eigene Begriffe in der Quellenverwaltung hinterlegen. Eine eigene Quelle („+ Eigene Quelle“) ist eine Merkliste mit Link; Jobradar fragt sie nicht ab. Uhrzeit des täglichen Suchlaufs und Benachrichtigung stellst du in der Konfiguration der App in Home Assistant ein.</p></div></section></main>
<div class="detail" id="detail"><div class="dialog" role="dialog" aria-modal="true" aria-labelledby="detail-title"><div class="dialog-head"><div><h3 id="detail-title"></h3><div class="company" id="detail-company"></div></div><button class="btn" id="close" aria-label="Schließen">✕</button></div><div class="meta" id="detail-meta"></div><section class="score-breakdown" id="score-breakdown" aria-live="polite"><strong>So setzt sich der Match-Score zusammen</strong><div id="score-breakdown-items" class="score-breakdown-items"></div></section><section class="score-breakdown" id="imported-info" hidden><strong>Bisherige Einschätzung</strong><div id="imported-items" class="score-breakdown-items"></div></section><ul class="history" id="detail-history" aria-label="Verlauf"></ul><label for="detail-status">Status</label><select id="detail-status"><option value="neu">Neu</option><option value="gemerkt">Gemerkt</option><option value="beworben">Beworben</option><option value="absage">Absage</option><option value="verworfen">Verworfen</option></select><label for="detail-notes">Notizen</label><textarea id="detail-notes" placeholder="Deine Notizen zur Stelle …"></textarea><div class="actions"><a id="source-link" target="_blank" rel="noopener">Originalanzeige öffnen ↗</a><button class="btn primary" id="save">Änderungen speichern</button></div></div></div>
<div class="detail" id="pair-detail"><div class="dialog" role="dialog" aria-modal="true" aria-labelledby="pair-heading"><div class="dialog-head"><div><h3 id="pair-heading">Handy koppeln</h3><div class="muted">QR-Code in der Jobradar-App scannen</div></div><button class="btn" id="pair-close" aria-label="Schließen">✕</button></div><label for="pair-url" style="margin-top:14px">Adresse, unter der das Handy Jobradar erreicht</label><input id="pair-url" type="url" maxlength="300" style="width:100%;margin:7px 0 6px"><p class="muted" style="margin:0 0 12px">Für unterwegs die Adresse eintragen, die auch über dein VPN gilt, zum Beispiel den Tailscale-Namen des Servers.</p><div class="actions" style="justify-content:flex-start"><button class="btn primary" id="pair-create">Code erzeugen</button><span class="muted" id="pair-status" aria-live="polite"></span></div><div id="pair-result" hidden><div id="pair-qr" style="background:#fff;border-radius:12px;padding:12px;margin:14px auto;max-width:300px"></div><label for="pair-code">Ohne Kamera: Code kopieren und in der App einfügen</label><textarea id="pair-code" readonly spellcheck="false" style="width:100%;min-height:80px;margin:7px 0 0;font-size:12px"></textarea></div></div></div>
<div class="detail" id="source-detail"><div class="dialog" role="dialog" aria-modal="true" aria-labelledby="source-heading"><div class="dialog-head"><div><h3 id="source-heading">Suchquelle</h3><div class="muted">Quelle und Suchbegriffe verwalten</div></div><button class="btn" id="source-close" aria-label="Schließen">✕</button></div><form id="source-form"><p class="muted" id="source-hint" style="margin:14px 0;padding:10px 12px;border:1px solid #6b4a1e;border-radius:10px;color:#ffc46b;font-size:13px" hidden>Eigene Quellen fragt Jobradar nicht selbst ab. Sie sind eine Merkliste mit Link, damit du die Seite von hier aus öffnen kannst. Automatisch durchsucht werden Arbeitsagentur, Karriere.NRW und service.bund.de.</p><label for="source-name">Name</label><input id="source-name" required maxlength="200" style="width:100%;margin:7px 0 14px"><label for="source-id">Technische ID (optional – sonst aus dem Namen gebildet)</label><input id="source-id" maxlength="100" placeholder="z. B. arbeitsagentur" style="width:100%;margin:7px 0 14px"><label for="source-type">Quellentyp</label><select id="source-type" style="width:100%;margin:7px 0 14px"><option value="web">Webseite</option><option value="api">API</option><option value="email">E-Mail</option><option value="manual">Manuell</option></select><label for="source-url">Basis-URL</label><input id="source-url" type="url" maxlength="2000" placeholder="https://…" style="width:100%;margin:7px 0 14px"><label for="source-queries">Suchbegriffe (eine Zeile pro Begriff)</label><textarea id="source-queries" placeholder="Systemadministrator&#10;IT-Infrastruktur" style="width:100%;margin:7px 0 14px"></textarea><label style="display:flex;align-items:center;gap:9px;margin:0 0 18px"><input id="source-enabled" type="checkbox" checked style="min-width:auto"> Quelle aktiv</label><div class="actions"><button type="button" class="btn" id="source-delete" style="display:none">Löschen</button><button type="submit" class="btn primary">Quelle speichern</button></div></form></div></div>
<div class="detail" id="rule-detail"><div class="dialog" role="dialog" aria-modal="true" aria-labelledby="rule-heading"><div class="dialog-head"><div><h3 id="rule-heading">Bewertungsregel</h3><div class="muted">Begriffe und Gewichtung festlegen</div></div><button class="btn" id="rule-close" aria-label="Schließen">✕</button></div><form id="rule-form"><label for="r-name">Name</label><input id="r-name" required maxlength="200" style="width:100%;margin:7px 0 14px"><label for="r-id">Technische ID (optional – sonst aus dem Namen gebildet)</label><input id="r-id" maxlength="100" placeholder="z. B. linux-erfahrung" style="width:100%;margin:7px 0 14px"><label for="r-category">Regeltyp</label><select id="r-category" style="width:100%;margin:7px 0 14px"><option value="positive">Positiv – Treffer aufwerten</option><option value="negative">Negativ – Treffer abwerten</option><option value="exclude">Ausschluss – Treffer aussortieren</option></select><label for="r-terms">Suchbegriffe (eine Zeile pro Begriff)</label><textarea id="r-terms" style="width:100%;margin:7px 0 14px"></textarea><label for="r-weight">Gewichtung (-100 bis +100)</label><input id="r-weight" type="number" min="-100" max="100" value="10" style="width:100%;margin:7px 0 14px"><label for="r-description">Beschreibung (optional)</label><textarea id="r-description" style="width:100%;margin:7px 0 14px;min-height:65px"></textarea><label style="display:flex;align-items:center;gap:9px;margin:0 0 14px"><input id="r-title" type="checkbox" style="min-width:auto"> Nur im Titel suchen</label><label style="display:flex;align-items:center;gap:9px;margin:0 0 18px"><input id="r-enabled" type="checkbox" checked style="min-width:auto"> Regel aktiv</label><div class="actions"><button type="button" class="btn" id="rule-delete" style="display:none">Löschen</button><button type="submit" class="btn primary">Regel speichern</button></div></form></div></div><div class="detail" id="profile-detail"><div class="dialog" role="dialog" aria-modal="true" aria-label="Suchprofil"><div class="dialog-head"><div><h3>Suchprofil</h3><div class="muted">Deine Kriterien für passende Stellen</div></div><button class="btn" id="profile-close" aria-label="Schließen">✕</button></div><form id="profile-form"><label for="p-location">Suchregion</label><input id="p-location" placeholder="z. B. Krefeld" style="width:100%;margin:7px 0 14px"><label for="p-radius">Umkreis in Kilometern</label><input id="p-radius" type="number" min="0" max="1000" value="50" style="width:100%;margin:7px 0 14px"><label style="display:flex;align-items:center;gap:9px;margin:0 0 14px"><input id="p-remote" type="checkbox" style="min-width:auto"> Bundesweite Remote-Stellen berücksichtigen</label><label for="p-roles">Gewünschte Positionen (eine pro Zeile)</label><textarea id="p-roles" placeholder="Systemadministrator&#10;IT-Infrastruktur-Spezialist" style="width:100%;margin:7px 0 14px"></textarea><label for="p-skills">Kenntnisse (eine pro Zeile)</label><textarea id="p-skills" placeholder="Windows Server&#10;VMware vSphere&#10;Linux" style="width:100%;margin:7px 0 14px"></textarea><label for="p-salary">Gehaltsziel brutto/Jahr in Euro</label><input id="p-salary" type="number" min="0" step="1000" placeholder="70000" style="width:100%;margin:7px 0 14px"><label for="p-public">Mindestanforderung öffentlicher Dienst</label><input id="p-public" placeholder="z. B. TVöD EG 11 / TV-L EG 11" style="width:100%;margin:7px 0 14px"><label for="p-exclusions">Ausschlussunternehmen (eine pro Zeile)</label><textarea id="p-exclusions" placeholder="Unternehmen, die nicht angezeigt werden sollen" style="width:100%;margin:7px 0 14px"></textarea><div class="actions"><button type="submit" class="btn primary">Profil speichern</button></div></form></div></div>
<div id="toast" role="status" aria-live="polite"></div>
<script src="qrcode.js"></script>
<script>
const $=id=>document.getElementById(id);let selected=null,jobs=[];const names={neu:"Neu",gemerkt:"Gemerkt",beworben:"Beworben",absage:"Absage",verworfen:"Verworfen"};
let toastTimer;function notify(text,bad,action){const t=$("toast");t.textContent=text;t.classList.toggle("bad",!!bad);t.classList.toggle("act",!!action);if(action){const b=document.createElement("button");b.className="btn";b.textContent=action.label;b.onclick=()=>{t.classList.remove("show");action.fn()};t.append(" ",b)}t.classList.add("show");clearTimeout(toastTimer);toastTimer=setTimeout(()=>t.classList.remove("show"),action?8000:Math.min(9000,Math.max(3500,String(text).length*55)))}
(()=>{const h=new Date().getHours();$("greeting").textContent=h<5?"Gute Nacht.":h<11?"Guten Morgen.":h<18?"Guten Tag.":"Guten Abend."})();
function setLive(state,text){const el=$("live");el.className="live"+(state?" "+state:"");el.textContent="● "+text}
const slug=t=>String(t||"").trim().toLowerCase().replace(/ä/g,"ae").replace(/ö/g,"oe").replace(/ü/g,"ue").replace(/ß/g,"ss").replace(/[^a-z0-9_-]+/g,"-").replace(/^-+|-+$/g,"");const safe=s=>String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));const date=s=>s?new Date(s).toLocaleDateString("de-DE"):"–";
async function api(path,options={}){const r=await fetch(path,{headers:{"Content-Type":"application/json"},...options});if(!r.ok)throw new Error((await r.json().catch(()=>({detail:r.statusText}))).detail||r.statusText);return r.status===204?null:r.json()}
function render(){const q=$("search").value.trim().toLowerCase(),st=$("status").value,min=Number($("minimum").value||0);const shown=jobs.filter(j=>(!st||j.status===st)&&(!min||(j.score??0)>=min)&&(!q||[j.title,j.company,j.location].some(v=>(v||"").toLowerCase().includes(q))));$("result-count").textContent=shown.length+" Treffer";$("jobs").innerHTML=shown.length?shown.map(j=>'<article class="job" tabindex="0" data-id="'+safe(j.id)+'"><div><h4>'+safe(j.title)+'</h4><div class="company">'+safe(j.company||"Unternehmen unbekannt")+'</div><div class="meta"><span>⌖ '+safe(j.location||"Ort offen")+'</span><span>'+safe(names[j.status]||j.status)+'</span><span>Zuletzt gesehen: '+date(j.last_seen_at)+'</span></div>'+quick(j)+'</div><div class="score">'+(j.score??"–")+'<small style="display:block;font-size:9px;font-weight:500">MATCH</small></div></article>').join(""):(jobs.length&&(q||st||min)?'<div class="empty">Keine Stelle passt zu diesen Filtern.<br><button class="btn" id="reset-filters">Filter zurücksetzen</button></div>':jobs.length?'<div class="empty">Keine passenden Stellen gefunden.</div>':firstSteps());bindQuick($("jobs"));$("jobs").querySelectorAll("[data-first]").forEach(b=>b.onclick=()=>{const f=b.dataset.first;if(f==="profil")$("profile-detail").classList.add("open");else if(f==="quelle"){show("einrichtung");window.scrollTo(0,0)}else runSearch()});document.querySelectorAll(".job").forEach(el=>{el.addEventListener("click",e=>{if(!e.target.closest("[data-set]"))openJob(el.dataset.id)});el.addEventListener("keydown",e=>{if(e.target!==el)return;if(e.key==="Enter"||e.key===" "){e.preventDefault();openJob(el.dataset.id)}})});const reset=$("reset-filters");if(reset)reset.onclick=()=>{$("search").value="";$("status").value="";$("minimum").value="";render();$("search").focus()}}
let loaded=false,lastRun=null;function firstSteps(){if(!loaded)return '<div class="empty">Stellenangebote werden geladen …</div>';const hasProfile=!!(profileData.location||(profileData.roles||[]).length),active=sourceItems.filter(s=>s.enabled&&s.searchable).length;if(hasProfile&&active&&lastRun)return '<div class="empty">Der letzte Suchlauf hat keine passende Stelle gefunden.<br>Mehr Treffer bringen ein größerer Umkreis oder weitere Positionen im Suchprofil.<br><button class="btn" data-first="profil">Suchprofil anpassen</button> <button class="btn primary" data-first="suche">Erneut suchen</button></div>';const step=(done,text,button)=>'<li'+(done?' class="done"':"")+'><span>'+(done?"✓ ":"")+text+'</span>'+(done?"":button)+'</li>';return '<div class="empty first"><strong>Noch keine Stellen – drei Schritte bis zur ersten Suche</strong><ol>'+step(hasProfile,"Suchprofil ausfüllen: Region und gewünschte Positionen",'<button class="btn" data-first="profil">Profil ausfüllen</button>')+step(active>0,"Eine Suchquelle einschalten: Arbeitsagentur, Karriere.NRW oder service.bund.de",'<button class="btn" data-first="quelle">Quelle hinzufügen</button>')+'<li><span>Den ersten Suchlauf starten</span><button class="btn primary" data-first="suche"'+(active?"":" disabled")+'>Suche starten</button></li></ol></div>'}
let profileData={};function lines(value){return Array.isArray(value)?value.join("\n"):""}async function loadProfile(){try{const result=await api("api/profile");profileData=result.data||{};$("profile-summary").innerHTML='<strong>'+safe(profileData.location||"Keine Region festgelegt")+'</strong><br>Umkreis: '+safe(profileData.radius_km??50)+' km<br>'+(profileData.nationwide_remote?"Bundesweite Remote-Jobs aktiv":"Nur regionale Suche")+'<br>'+(profileData.roles?.length||0)+' Zielpositionen · '+(profileData.skills?.length||0)+' Kenntnisse<br>Gehaltsziel: '+(profileData.salary_min?Number(profileData.salary_min).toLocaleString("de-DE")+" €":"Nicht festgelegt");$("p-location").value=profileData.location||"";$("p-radius").value=profileData.radius_km??50;$("p-remote").checked=!!profileData.nationwide_remote;$("p-roles").value=lines(profileData.roles);$("p-skills").value=lines(profileData.skills);$("p-salary").value=profileData.salary_min??"";$("p-public").value=profileData.public_service_minimum||"";$("p-exclusions").value=lines(profileData.exclusions);if(!jobs.length)render()}catch(e){$("profile-summary").textContent="Profil konnte nicht geladen werden: "+e.message}}async function saveProfile(e){e.preventDefault();const data={...profileData,location:$("p-location").value.trim(),radius_km:Number($("p-radius").value||0),nationwide_remote:$("p-remote").checked,roles:$("p-roles").value.split("\n").map(x=>x.trim()).filter(Boolean),skills:$("p-skills").value.split("\n").map(x=>x.trim()).filter(Boolean),salary_min:$("p-salary").value?Number($("p-salary").value):null,public_service_minimum:$("p-public").value.trim(),exclusions:$("p-exclusions").value.split("\n").map(x=>x.trim()).filter(Boolean)};try{await api("api/profile",{method:"PUT",body:JSON.stringify({data})});profileData=data;$("profile-detail").classList.remove("open");await loadProfile()}catch(e){notify("Profil konnte nicht gespeichert werden: "+e.message,true)}}$("edit-profile").onclick=()=>$("profile-detail").classList.add("open");$("profile-close").onclick=()=>$("profile-detail").classList.remove("open");$("profile-form").onsubmit=saveProfile;
let ruleItems=[],editingRule=null;async function loadRules(){try{const d=await api("api/rules");ruleItems=d.items||[];$("rules").innerHTML=ruleItems.length?ruleItems.map(r=>'<div class="status-row" style="align-items:center;gap:8px"><span><b style="color:var(--text)">'+safe(r.data.name||r.id)+'</b><small style="display:block;color:var(--muted)">'+safe(({positive:"Positiv",negative:"Negativ",exclude:"Ausschluss"})[r.data.category]||"Regel")+' · '+(r.data.enabled===false?"Pausiert":"Aktiv")+' · Gewicht '+safe(r.data.weight??0)+(r.data.scope==="title"?" · nur Titel":"")+'</small></span><button class="btn" data-rule="'+safe(r.id)+'" style="padding:5px 8px">Bearbeiten</button></div>').join(""):'<div class="muted">Noch keine Bewertungsregeln angelegt.</div>';document.querySelectorAll("[data-rule]").forEach(b=>b.onclick=()=>editRule(b.dataset.rule))}catch(e){$("rules").textContent="Regeln konnten nicht geladen werden: "+e.message}}function editRule(id){editingRule=ruleItems.find(r=>r.id===id)||null;const d=editingRule?.data||{};$("rule-heading").textContent=editingRule?"Regel bearbeiten":"Regel hinzufügen";$("r-id").value=editingRule?.id||"";$("r-id").disabled=!!editingRule;$("r-name").value=d.name||"";$("r-category").value=d.category||"positive";$("r-terms").value=(d.terms||[]).join("\n");$("r-weight").value=d.weight??10;$("r-description").value=d.description||"";$("r-enabled").checked=d.enabled!==false;$("r-title").checked=d.scope==="title";$("rule-delete").style.display=editingRule?"inline-block":"none";$("rule-detail").classList.add("open")}async function saveRule(e){e.preventDefault();const id=slug($("r-id").value)||slug($("r-name").value);const weight=Number($("r-weight").value);if(!id||!Number.isFinite(weight)||weight < -100||weight > 100){notify("Bitte Namen und Gewichtung prüfen.",true);return}if(!editingRule&&ruleItems.some(r=>r.id===id)){notify("Es gibt schon eine Regel mit der ID „"+id+"“. Bitte einen anderen Namen oder eine eigene ID wählen.",true);return}const data={name:$("r-name").value.trim(),category:$("r-category").value,terms:$("r-terms").value.split("\n").map(x=>x.trim()).filter(Boolean),weight,description:$("r-description").value.trim(),enabled:$("r-enabled").checked,scope:$("r-title").checked?"title":undefined};try{await api("api/rules/"+encodeURIComponent(id),{method:"PUT",body:JSON.stringify({data})});$("rule-detail").classList.remove("open");await loadRules()}catch(e){notify("Regel konnte nicht gespeichert werden: "+e.message,true)}}async function deleteRule(){if(!editingRule)return;const old=editingRule;try{await api("api/rules/"+encodeURIComponent(old.id),{method:"DELETE"});$("rule-detail").classList.remove("open");await loadRules();notify("Regel „"+(old.data?.name||old.id)+"“ gelöscht",false,{label:"Rückgängig",fn:async()=>{try{await api("api/rules/"+encodeURIComponent(old.id),{method:"PUT",body:JSON.stringify({data:old.data})});await loadRules();notify("Regel wiederhergestellt")}catch(e){notify("Wiederherstellen fehlgeschlagen: "+e.message,true)}}})}catch(e){notify("Löschen fehlgeschlagen: "+e.message,true)}}$("add-rule").onclick=()=>editRule(null);$("rule-close").onclick=()=>$("rule-detail").classList.remove("open");$("rule-form").onsubmit=saveRule;$("rule-delete").onclick=deleteRule;
let sourceItems=[],supportedIds=[],editingSource=null;const sourceLine=s=>s.searchable?safe(({web:"Web",api:"API",email:"E-Mail",manual:"Manuell"})[s.source_type]||s.source_type)+' · '+(s.enabled?"Aktiv":"Pausiert"):'<span class="manual">Merkliste – wird nicht automatisch abgefragt</span>'+(/^https?:\/\//i.test(s.base_url||"")?' · <a href="'+safe(s.base_url)+'" target="_blank" rel="noopener">Öffnen ↗</a>':"");async function loadSources(){try{const data=await api("api/sources");sourceItems=data.items;supportedIds=data.supported||[];$("sources").innerHTML=sourceItems.length?sourceItems.map(s=>'<div class="status-row" style="align-items:center;gap:8px"><span><b style="color:var(--text)">'+safe(s.name)+'</b><small style="display:block;color:var(--muted)">'+sourceLine(s)+'</small></span><button class="btn" data-source="'+safe(s.id)+'" style="padding:5px 8px">Bearbeiten</button></div>').join(""):'<div class="muted">Noch keine Quellen angelegt.</div>';document.querySelectorAll("[data-source]").forEach(b=>b.onclick=()=>editSource(b.dataset.source));[["add-ba-source","arbeitsagentur"],["add-karriere-source","karriere-nrw"],["add-bund-source","bund"]].forEach(([b,id])=>{$(b).hidden=sourceItems.some(s=>s.id===id)});if(!jobs.length)render()}catch(e){$("sources").textContent="Quellen konnten nicht geladen werden: "+e.message}}function editSource(id){editingSource=sourceItems.find(s=>s.id===id)||null;$("source-heading").textContent=editingSource?"Quelle bearbeiten":"Quelle hinzufügen";$("source-id").value=editingSource?.id||"";$("source-id").disabled=!!editingSource;$("source-name").value=editingSource?.name||"";$("source-type").value=editingSource?.source_type||"web";$("source-type").disabled=!!editingSource?.searchable;$("source-hint").hidden=!!editingSource?.searchable;$("source-url").value=editingSource?.base_url||"";$("source-queries").value=(editingSource?.queries||[]).join("\n");$("source-enabled").checked=editingSource?.enabled??true;$("source-delete").style.display=editingSource?"inline-block":"none";$("source-detail").classList.add("open")}async function saveSource(e){e.preventDefault();const id=slug($("source-id").value)||slug($("source-name").value);if(!id){notify("Bitte einen Namen eingeben.",true);return}if(!editingSource&&sourceItems.some(s=>s.id===id)){notify("Es gibt schon eine Quelle mit der ID „"+id+"“. Bitte einen anderen Namen oder eine eigene ID wählen.",true);return}const payload={name:$("source-name").value.trim(),source_type:$("source-type").value,base_url:$("source-url").value.trim()||null,enabled:$("source-enabled").checked,queries:$("source-queries").value.split("\n").map(x=>x.trim()).filter(Boolean),config:editingSource?.config||{}};try{await api("api/sources/"+encodeURIComponent(id),{method:"PUT",body:JSON.stringify(payload)});$("source-detail").classList.remove("open");await loadSources()}catch(e){notify("Quelle konnte nicht gespeichert werden: "+e.message,true)}}async function deleteSource(){if(!editingSource)return;const old=editingSource;try{await api("api/sources/"+encodeURIComponent(old.id),{method:"DELETE"});$("source-detail").classList.remove("open");await loadSources();notify("Quelle „"+old.name+"“ gelöscht",false,{label:"Rückgängig",fn:async()=>{try{await api("api/sources/"+encodeURIComponent(old.id),{method:"PUT",body:JSON.stringify({name:old.name,source_type:old.source_type,base_url:old.base_url||null,enabled:!!old.enabled,queries:old.queries||[],config:old.config||{}})});await loadSources();notify("Quelle wiederhergestellt")}catch(e){notify("Wiederherstellen fehlgeschlagen: "+e.message,true)}}})}catch(e){notify("Löschen fehlgeschlagen: "+e.message,true)}}async function addKarriereSource(){if(sourceItems.some(s=>s.id==="karriere-nrw")){notify("Karriere.NRW ist bereits eingerichtet. Du kannst die Quelle über „Bearbeiten“ anpassen.");return}try{await api("api/sources/karriere-nrw",{method:"PUT",body:JSON.stringify({name:"Karriere.NRW",source_type:"api",base_url:"https://api.karriere.nrw/v1.0/opennrw",enabled:true,queries:[],config:{limit:50}})});await loadSources();notify("Karriere.NRW wurde aktiviert. Die Suchbegriffe und der Umkreis können im Suchprofil angepasst werden.")}catch(e){notify("Karriere.NRW konnte nicht eingerichtet werden: "+e.message,true)}}async function addBaSource(){if(sourceItems.some(s=>s.id==="arbeitsagentur")){notify("Die Arbeitsagentur ist bereits eingerichtet. Du kannst die Quelle über „Bearbeiten“ anpassen.");return}try{await api("api/sources/arbeitsagentur",{method:"PUT",body:JSON.stringify({name:"Arbeitsagentur",source_type:"api",base_url:"https://rest.arbeitsagentur.de/jobboerse/jobsuche-service",enabled:true,queries:[],config:{days:7,min_score:55,max_details:40}})});await loadSources();notify("Die Arbeitsagentur wurde aktiviert. Suchbegriffe, Umkreis und bundesweite Remote-Stellen kommen aus dem Suchprofil.")}catch(e){notify("Die Arbeitsagentur konnte nicht eingerichtet werden: "+e.message,true)}}async function addBundSource(){if(sourceItems.some(s=>s.id==="bund")){notify("service.bund.de ist bereits eingerichtet. Du kannst die Quelle über „Bearbeiten“ anpassen.");return}if(!confirm("service.bund.de schließt Suchseiten in seiner robots.txt für automatische Abrufe aus. Jobradar liest den angebotenen RSS-Feed nur einmal je Suchlauf und wartet 30 Sekunden zwischen den Suchbegriffen. Trotzdem einrichten?"))return;try{await api("api/sources/bund",{method:"PUT",body:JSON.stringify({name:"service.bund.de",source_type:"api",base_url:"https://www.service.bund.de",enabled:true,queries:[],config:{limit:150}})});await loadSources();notify("service.bund.de wurde aktiviert. Je Suchbegriff dauert die Abfrage 30 Sekunden; weniger eigene Begriffe in der Quelle verkürzen den Lauf.")}catch(e){notify("service.bund.de konnte nicht eingerichtet werden: "+e.message,true)}}async function loadSchedule(){try{const s=await api("api/schedule");$("schedule-info").textContent=s.search_time?"Täglicher Suchlauf ab "+s.search_time+" Uhr · Benachrichtigung "+(s.notify?"ab "+s.notify_min_score+" Punkten":"aus"):"Kein täglicher Suchlauf eingestellt."}catch(e){$("schedule-info").textContent=""}}$("add-ba-source").onclick=addBaSource;$("add-karriere-source").onclick=addKarriereSource;$("add-bund-source").onclick=addBundSource;$("add-source").onclick=()=>editSource(null);$("source-close").onclick=()=>$("source-detail").classList.remove("open");$("source-form").onsubmit=saveSource;$("source-delete").onclick=deleteSource;
async function runSearch(){const button=$("run-search"),feedback=$("search-feedback");if(!sourceItems.some(s=>s.enabled&&s.searchable)){feedback.textContent="Es ist noch keine Quelle eingeschaltet, die Jobradar abfragen kann. Lege unter „Einrichtung“ Arbeitsagentur, Karriere.NRW oder service.bund.de an.";notify("Noch keine abfragbare Suchquelle eingeschaltet.",false,{label:"Einrichtung öffnen",fn:()=>{show("einrichtung");window.scrollTo(0,0)}});return}button.disabled=true;button.textContent="Suche läuft …";feedback.textContent="Quellen werden abgefragt. Das kann einen Moment dauern.";notify("Suche läuft …");try{const result=await api("api/search/run",{method:"POST"});const run=result.run;feedback.textContent="Abgeschlossen: "+run.jobs_found+" Anzeigen gefunden, davon "+run.jobs_new+" neu. Tatsächlich abgefragt: "+result.sources_checked+" Quelle(n)."+(result.sources_skipped?.length?" Nicht abgefragt (Merkliste): "+result.sources_skipped.map(s=>s.name).join(", ")+".":"")+(result.errors?.length?" Fehler: "+result.errors.join("; "):"");notify(result.errors?.length?"Suchlauf mit Fehlern beendet – Einzelheiten unter „Stellensuche“.":!result.sources_checked?"Keine eingeschaltete Quelle ist angebunden. Abgefragt werden Arbeitsagentur, Karriere.NRW und service.bund.de.":run.jobs_new?run.jobs_new+" neue "+(run.jobs_new===1?"Stelle":"Stellen")+" gefunden.":"Suchlauf beendet: keine neuen Stellen.",!!result.errors?.length||!result.sources_checked);await refresh();}catch(e){feedback.textContent="Suchlauf fehlgeschlagen: "+e.message;notify("Suchlauf fehlgeschlagen: "+e.message,true);}finally{button.disabled=false;button.textContent="Suche starten";}}
$("run-search").onclick=runSearch;
let importPayload=null;
function importReport(r){const c=r.collections||{};const parts=Object.entries(c).map(([k,v])=>safe(k)+": "+v.to_import+" von "+v.found+(v.already_imported?" ("+v.already_imported+" schon übernommen)":""));let html='<strong>'+(r.applied?"Übernommen":(r.dry_run?"Probelauf":"Nicht übernommen"))+'</strong><br>'+parts.join("<br>");if(r.errors&&r.errors.length)html+='<br><strong style="color:#ff9b9b">Fehler ('+r.errors.length+')</strong><br>'+r.errors.map(safe).join("<br>");if(r.warnings&&r.warnings.length)html+='<br><strong>Hinweise ('+r.warnings.length+')</strong><br>'+r.warnings.slice(0,12).map(safe).join("<br>")+(r.warnings.length>12?"<br>…":"");return html}
async function postImport(dry){const r=await fetch("api/import?dry_run="+dry+"&overwrite_profile="+$("import-overwrite").checked,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(importPayload)});const body=await r.json().catch(()=>({}));if(!r.ok&&!body.collections)throw new Error(typeof body.detail==="string"?body.detail:r.statusText);return body}
async function importCheck(){$("import-apply").disabled=true;const f=$("import-file").files[0],pasted=$("import-text").value.trim();if(!f&&!pasted){$("import-result").textContent="Bitte zuerst die Exportdatei auswählen oder den Export einfügen.";return}try{importPayload=JSON.parse(f?await f.text():pasted);const r=await postImport(true);$("import-result").innerHTML=importReport(r);$("import-apply").disabled=r.errors.length>0}catch(e){importPayload=null;$("import-result").textContent="Probelauf fehlgeschlagen: "+e.message}}
async function importApply(){if(!importPayload||!confirm("Daten jetzt übernehmen?"))return;$("import-apply").disabled=true;try{const r=await postImport(false);$("import-result").innerHTML=importReport(r);await refresh();loadProfile();loadRules()}catch(e){$("import-result").textContent="Übernahme fehlgeschlagen: "+e.message}}
$("import-check").onclick=importCheck;$("import-apply").onclick=importApply;$("import-file").onchange=()=>{importPayload=null;$("import-apply").disabled=true;$("import-result").textContent="Datei gewählt. Jetzt den Probelauf starten."};$("import-overwrite").onchange=()=>{$("import-apply").disabled=true};$("import-text").oninput=()=>{importPayload=null;$("import-apply").disabled=true;$("import-result").textContent=$("import-text").value.trim()?"Export eingefügt. Jetzt den Probelauf starten.":""};
// Schnellknöpfe: nächster sinnvoller Schritt je Status, wirkt sofort, mit Rückgängig.
const NEXT={neu:[["gemerkt","Merken"],["verworfen","Verwerfen"]],gemerkt:[["beworben","Beworben"],["verworfen","Verwerfen"]],beworben:[["absage","Absage"],["gemerkt","Zurück zu Gemerkt"]],absage:[["beworben","Wieder offen"]],verworfen:[["neu","Wiederherstellen"]]};
function quick(j){const n=NEXT[j.status]||[];return n.length?'<div class="quick">'+n.map(([st,l])=>'<button class="btn" data-set="'+st+'" data-job="'+safe(j.id)+'" data-from="'+safe(j.status)+'" aria-label="'+safe(l+": "+j.title)+'">'+safe(l)+'</button>').join("")+'</div>':""}
function bindQuick(root){root.querySelectorAll("[data-set]").forEach(b=>b.onclick=e=>{e.stopPropagation();setStatus(b.dataset.job,b.dataset.set,b.dataset.from,b)})}
async function setStatus(id,st,from,btn,quiet){if(btn)btn.disabled=true;try{await api("api/jobs/"+encodeURIComponent(id),{method:"PATCH",body:JSON.stringify({status:st})});if(!quiet)notify("Status: "+names[st],false,{label:"Rückgängig",fn:()=>setStatus(id,from,st,null,true)});else notify("Zurückgesetzt");await refresh();if(view==="bewerbungen")loadPipeline()}catch(e){if(btn)btn.disabled=false;notify("Status konnte nicht geändert werden: "+e.message,true)}}
async function loadPipeline(){const cols=["gemerkt","beworben","absage"];try{const res=await Promise.all(cols.map(c=>api("api/jobs?limit=200&sort=status&status="+c)));const now=Date.now();cols.forEach((c,i)=>{const items=res[i].items;$("pipe-n-"+c).textContent=res[i].total;$("pipe-"+c).innerHTML=items.length?items.map(j=>{const at=j.status_changed_at||j.updated_at;const days=at?Math.floor((now-new Date(at))/864e5):null;const old=c==="beworben"&&days!=null&&days>=14;const label={gemerkt:"Gemerkt",beworben:"Beworben",absage:"Absage"}[c];return'<div class="pipe-card"><h4><a href="#" data-open="'+safe(j.id)+'">'+safe(j.title)+'</a></h4><div class="company">'+safe(j.company||"Unternehmen unbekannt")+'</div><div class="when'+(old?" old":"")+'">'+label+" am "+date(at)+(old?" · seit "+days+" Tagen ohne Antwort":"")+'</div>'+quick(j)+'</div>'}).join(""):'<div class="muted">'+({gemerkt:"Noch nichts gemerkt. In „Stellen“ mit „Merken“ hierher holen.",beworben:"Noch keine Bewerbung eingetragen.",absage:"Keine Absagen."})[c]+'</div>';bindQuick($("pipe-"+c))});document.querySelectorAll("[data-open]").forEach(a=>a.onclick=e=>{e.preventDefault();openJob(a.dataset.open)})}catch(e){notify("Bewerbungen konnten nicht geladen werden: "+e.message,true)}}
async function loadJobs(){const all=[];for(let offset=0;offset<5000;offset+=200){const page=await api("api/jobs?compact=true&limit=200&offset="+offset+"&sort="+encodeURIComponent($("sort").value));all.push(...page.items);if(all.length>=page.total||!page.items.length)break}return all}
async function refresh(){try{const pair=await Promise.all([api("api/overview"),loadJobs()]);const o=pair[0];jobs=pair[1];loaded=true;lastRun=o.latest_run;$("total").textContent=o.jobs_total;$("new").textContent=o.jobs_by_status.neu||0;$("saved").textContent=o.jobs_by_status.gemerkt||0;$("average").textContent=o.average_score==null?"–":o.average_score;$("status-list").innerHTML=Object.entries(names).map(([k,v])=>'<div class="status-row"><span>'+v+'</span><b>'+(o.jobs_by_status[k]||0)+'</b></div>').join("");$("last-run").innerHTML=o.latest_run?'<strong>'+safe(({success:"Erfolgreich",partial:"Teilweise erfolgreich",failed:"Fehlgeschlagen",running:"Läuft"})[o.latest_run.status]||o.latest_run.status)+'</strong><br>'+date(o.latest_run.started_at)+'<br>'+o.latest_run.jobs_found+' Anzeigen gefunden · '+o.latest_run.jobs_new+' neu':"Noch keine Suchläufe erfasst.";$("updated").textContent="Aktualisiert: "+new Date().toLocaleTimeString("de-DE",{hour:"2-digit",minute:"2-digit"});setLive(o.latest_run&&o.latest_run.status==="failed"?"warn":"",o.latest_run&&o.latest_run.status==="failed"?"Letzter Suchlauf fehlgeschlagen":"System bereit");$("pipe-count").textContent=(o.jobs_by_status.gemerkt||0)+(o.jobs_by_status.beworben||0);render();if(view==="bewerbungen")loadPipeline()}catch(e){$("jobs").innerHTML='<div class="empty">Daten konnten nicht geladen werden: '+safe(e.message)+'<br><button class="btn" id="retry-load">Erneut versuchen</button></div>';$("retry-load").onclick=refresh;$("updated").textContent="Verbindung fehlgeschlagen";setLive("bad","Keine Verbindung")}}
async function openJob(id){try{selected=await api("api/jobs/"+encodeURIComponent(id));$("detail-title").textContent=selected.title;$("detail-company").textContent=selected.company||"Unternehmen unbekannt";$("detail-meta").textContent=[selected.location,selected.source,selected.score!=null?selected.score+" Match-Punkte":null].filter(Boolean).join(" · ");const factors=selected.score_breakdown||[];$("score-breakdown-items").innerHTML=factors.length?factors.map(f=>'<div class="score-factor"><span>'+safe(f.label)+'</span><b>'+(Number(f.points)>0?"+":"")+Number(f.points)+' Pkt.</b><small>'+safe(f.detail)+'</small></div>').join(""):'<span class="muted">Keine Bewertungsdetails verfügbar.</span>';const imp=selected.imported;$("imported-info").hidden=!imp;if(imp){$("imported-items").innerHTML=[["Passt, weil",imp.why],["Aber",imp.concerns],["Gehalt",imp.salary],["Homeoffice",imp.homeoffice===true?"ja":imp.homeoffice===false?"nein":""],["Veröffentlicht",imp.published]].filter(x=>x[1]).map(x=>'<div class="score-factor"><span>'+safe(x[0])+'</span><small>'+safe(x[1])+'</small></div>').join("")||'<span class="muted">Keine weiteren Angaben.</span>'}const hist=selected.status_history||[];$("detail-history").innerHTML=hist.length?hist.map(h=>'<li><b>'+safe(names[h.status]||h.status)+'</b> · '+date(h.at)+'</li>').join(""):"";$("detail-history").hidden=!hist.length;$("detail-status").value=selected.status;$("detail-notes").value=selected.notes||"";$("source-link").href=selected.url||"#";$("source-link").style.visibility=selected.url?"visible":"hidden";$("detail").classList.add("open")}catch(e){notify(e.message,true)}}
$("close").onclick=()=>$("detail").classList.remove("open");$("save").onclick=async()=>{if(!selected)return;const b=$("save");b.disabled=true;try{await api("api/jobs/"+encodeURIComponent(selected.id),{method:"PATCH",body:JSON.stringify({status:$("detail-status").value,notes:$("detail-notes").value})});$("detail").classList.remove("open");notify("Gespeichert");await refresh();if(view==="bewerbungen")loadPipeline()}catch(e){notify("Speichern fehlgeschlagen: "+e.message,true)}finally{b.disabled=false}};
// Fenster: Escape und Klick daneben schließen; Fokus wandert ins Fenster und danach zurück.
// Handy-App: Kopplungscode als QR-Code und Liste der gekoppelten Geräte.
let pairTimer;async function loadDevices(){try{const meta=await api("api/meta");$("app-panel").hidden=!meta.pairing;if(!meta.pairing)return;const d=await api("api/devices");$("devices").innerHTML=d.items.length?d.items.map(x=>'<div class="status-row" style="align-items:center;gap:8px"><span><b style="color:var(--text)">'+safe(x.name)+'</b><small style="display:block;color:var(--muted)">Gekoppelt am '+date(x.created_at)+(x.last_seen_at?" · zuletzt aktiv "+date(x.last_seen_at):"")+'</small></span><button class="btn" data-device="'+safe(x.id)+'" data-name="'+safe(x.name)+'" style="padding:5px 8px">Entfernen</button></div>').join(""):'<div class="muted">Noch kein Handy gekoppelt.</div>';document.querySelectorAll("[data-device]").forEach(b=>b.onclick=()=>removeDevice(b.dataset.device,b.dataset.name))}catch(e){$("devices").textContent="Geräte konnten nicht geladen werden: "+e.message}}
async function removeDevice(id,name){try{await api("api/devices/"+encodeURIComponent(id),{method:"DELETE"});await loadDevices();notify("„"+name+"“ entfernt. Das Handy muss neu gekoppelt werden.")}catch(e){notify("Entfernen fehlgeschlagen: "+e.message,true)}}
async function createPairing(){const status=$("pair-status");clearTimeout(pairTimer);$("pair-result").hidden=true;status.textContent="";try{const p=await api("api/pairing",{method:"POST",body:JSON.stringify({server_url:$("pair-url").value.trim()})});const text=JSON.stringify({type:p.type,version:p.version,server_url:p.server_url,pairing_secret:p.pairing_secret});const qr=qrcode(0,"M");qr.addData(text);qr.make();$("pair-qr").innerHTML=qr.createSvgTag({cellSize:4,margin:2,scalable:true});$("pair-code").value=text;$("pair-url").value=p.server_url;$("pair-result").hidden=false;status.textContent="Gilt zehn Minuten und nur einmal.";try{localStorage.setItem("jobradar.pairUrl",p.server_url)}catch{}pairTimer=setTimeout(()=>{$("pair-result").hidden=true;status.textContent="Der Code ist abgelaufen."},(p.expires_in||600)*1000)}catch(e){status.textContent=e.message}}
$("pair-open").onclick=()=>{let url=location.origin;try{url=localStorage.getItem("jobradar.pairUrl")||url}catch{}$("pair-url").value=url;$("pair-result").hidden=true;$("pair-status").textContent="";$("pair-detail").classList.add("open")};$("pair-close").onclick=()=>$("pair-detail").classList.remove("open");$("pair-create").onclick=createPairing;new MutationObserver(()=>{if(!$("pair-detail").classList.contains("open")){clearTimeout(pairTimer);$("pair-qr").innerHTML="";$("pair-code").value="";loadDevices()}}).observe($("pair-detail"),{attributes:true,attributeFilter:["class"]});
let lastFocus=null;const dialogs=["detail","source-detail","rule-detail","profile-detail","pair-detail"];
new MutationObserver(list=>list.forEach(m=>{const el=m.target;if(el.classList.contains("open")){if(!el.dataset.shown){el.dataset.shown="1";lastFocus=document.activeElement;setTimeout(()=>{const f=el.querySelector(".dialog form input:not([disabled]),.dialog form select,.dialog form textarea")||el.querySelector("select,textarea,button");if(f)f.focus()},20)}}else if(el.dataset.shown){delete el.dataset.shown;if(lastFocus&&lastFocus.focus&&document.contains(lastFocus))lastFocus.focus()}})).observe(document.body,{subtree:true,attributes:true,attributeFilter:["class"]});
dialogs.forEach(id=>$(id).addEventListener("click",e=>{if(e.target===$(id))$(id).classList.remove("open")}));
document.addEventListener("keydown",e=>{const open=dialogs.map($).filter(d=>d.classList.contains("open")).pop();if(!open)return;if(e.key==="Escape"){open.classList.remove("open");return}if(e.key!=="Tab")return;const f=[...open.querySelectorAll("a[href],button,input,select,textarea")].filter(x=>!x.disabled&&x.offsetParent!==null);if(!f.length)return;const first=f[0],last=f[f.length-1];if(e.shiftKey&&document.activeElement===first){e.preventDefault();last.focus()}else if(!e.shiftKey&&(document.activeElement===last||!open.contains(document.activeElement))){e.preventDefault();first.focus()}});["search","status","minimum"].forEach(id=>$(id).addEventListener(id==="search"?"input":"change",render));$("sort").addEventListener("change",()=>{try{localStorage.setItem("jobradar.sort",$("sort").value)}catch{}refresh()});try{const so=localStorage.getItem("jobradar.sort");if(so&&[...$("sort").options].some(o=>o.value===so))$("sort").value=so}catch{}
// Ansichten: Stellen, Bewerbungen, Einrichtung – die Adresse merkt sich die Ansicht.
let view="stellen";const VIEWS=["stellen","bewerbungen","einrichtung"];
function show(v,focus){if(!VIEWS.includes(v))v="stellen";view=v;VIEWS.forEach(x=>{$("view-"+x).hidden=x!==v;const t=$("tab-"+x);t.setAttribute("aria-selected",String(x===v));t.tabIndex=x===v?0:-1});if(location.hash!=="#"+v)history.replaceState(null,"","#"+v);if(v==="bewerbungen")loadPipeline();if(focus)$("tab-"+v).focus()}
document.querySelectorAll(".views [data-view]").forEach(b=>{b.onclick=()=>show(b.dataset.view);b.onkeydown=e=>{const i=VIEWS.indexOf(view);if(e.key==="ArrowRight"){e.preventDefault();show(VIEWS[(i+1)%3],true)}if(e.key==="ArrowLeft"){e.preventDefault();show(VIEWS[(i+2)%3],true)}}});
document.querySelectorAll("[data-goto]").forEach(b=>b.onclick=()=>{show(b.dataset.goto);window.scrollTo(0,0)});
window.addEventListener("hashchange",()=>show(location.hash.slice(1)));
show(location.hash.slice(1));
refresh();loadSources();loadProfile();loadRules();loadSchedule();loadDevices();
</script></body></html>"""


@app.get("/api/health")
def health() -> dict[str, str]:
    ready = database_is_ready()
    return {"status": "ok" if ready else "degraded", "service": "jobradar", "database": "ready" if ready else "not_ready"}


@app.get("/api/meta")
def metadata() -> dict[str, Any]:
    return {
        "name": "Jobradar",
        "version": app.version,
        "mode": "standalone",
        # Die Handy-App erreicht nur den eigenständigen Dienst, nicht Home-Assistant-Ingress.
        "pairing": not os.environ.get("SUPERVISOR_TOKEN"),
    }


@app.get("/qrcode.js", include_in_schema=False)
def qrcode_script() -> FileResponse:
    return FileResponse(
        os.path.join(os.path.dirname(__file__), "static", "qrcode.js"),
        media_type="text/javascript",
        headers={"Cache-Control": "public, max-age=86400"},
    )


# ---------- Handy-App ----------
class PairingCreate(BaseModel):
    server_url: str = Field(min_length=1, max_length=300)


class PairRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    pairing_secret: str = Field(min_length=1, max_length=200)
    device_name: str = Field(default="Handy", max_length=80)


def _web_session_only(request: Request) -> None:
    """Geräte verwalten darf nur die Oberfläche, kein gekoppeltes Handy."""
    if getattr(request.state, "device_id", None):
        raise HTTPException(status_code=403, detail="Geräte lassen sich nur in der Weboberfläche verwalten.")
    if os.environ.get("SUPERVISOR_TOKEN"):
        raise HTTPException(
            status_code=409,
            detail="Die Handy-App braucht den eigenständigen Jobradar (Docker), nicht die Home-Assistant-App.",
        )


@app.post("/api/pairing", status_code=201)
def create_pairing(payload: PairingCreate, request: Request) -> dict[str, Any]:
    """Neuer einmaliger Kopplungscode für die Handy-App; ein früherer wird ungültig."""
    _web_session_only(request)
    try:
        server_url = normalize_server_url(payload.server_url)
    except ValueError as err:
        raise HTTPException(status_code=422, detail=str(err)) from err
    return {
        "type": PAYLOAD_TYPE,
        "version": PAYLOAD_VERSION,
        "server_url": server_url,
        "pairing_secret": new_pairing_secret(),
        "expires_in": 600,
    }


@app.post("/api/pair", status_code=201)
def pair_device(payload: PairRequest, request: Request) -> dict[str, Any]:
    """Tauscht den Kopplungscode gegen ein Geräte-Token."""
    if not redeem_pairing_secret(payload.pairing_secret):
        recent = getattr(request.state, "login_recent", None)
        if recent is not None:
            peer = request.client.host if request.client else ""
            _note_login_failure(peer, recent, time.monotonic())
        raise HTTPException(
            status_code=403,
            detail="Der Kopplungscode ist abgelaufen oder schon benutzt. Erzeuge in Jobradar einen neuen.",
        )
    with connect() as db:
        device = create_device(db, payload.device_name or "Handy", now_iso())
    return {**device, "name": payload.device_name or "Handy", "version": app.version}


@app.get("/api/devices")
def list_devices(request: Request) -> dict[str, Any]:
    _web_session_only(request)
    with connect() as db:
        rows = db.execute(
            "SELECT id, name, created_at, last_seen_at FROM devices ORDER BY created_at DESC"
        ).fetchall()
    return {"items": [dict(row) for row in rows]}


@app.delete("/api/devices/{device_id}", status_code=204)
def delete_device(device_id: str, request: Request) -> None:
    _web_session_only(request)
    with connect() as db:
        cursor = db.execute("DELETE FROM devices WHERE id = ?", (device_id,))
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="Gerät nicht gefunden")


@app.delete("/api/session", status_code=204)
def end_session(request: Request) -> None:
    """Die Handy-App meldet sich ab: Ihr Token gilt danach nicht mehr."""
    device_id = getattr(request.state, "device_id", None)
    if not device_id:
        raise HTTPException(status_code=400, detail="Nur für gekoppelte Handys.")
    with connect() as db:
        db.execute("DELETE FROM devices WHERE id = ?", (device_id,))


@app.get("/api/schedule")
def schedule() -> dict[str, Any]:
    """Täglicher Suchplan laut den App-Optionen."""
    options = getattr(app.state, "options", None) or load_options()
    return {
        "search_time": options["search_time"] or None,
        "notify": bool(options["notify_service"]),
        "notify_min_score": options["notify_min_score"],
        "last_scheduled": last_scheduled_date(),
        "supported_sources": sorted(SOURCE_ADAPTERS),
    }


@app.get("/api/backups")
def backups() -> dict[str, Any]:
    items = [
        {
            "file": path.name,
            "size_bytes": path.stat().st_size,
            "created_at": datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat(),
        }
        for path in list_backups()
    ]
    return {"items": items}


@app.post("/api/backups", status_code=201)
def create_manual_backup() -> dict[str, Any]:
    try:
        path = create_backup(reason="manual")
        info = verify_backup(path)
        prune_backups()
    except BackupError as err:
        raise HTTPException(status_code=500, detail=str(err)) from err
    return info


# Feste Sortierungen; nie Nutzereingaben in ORDER BY einsetzen.
_JOB_ORDER = {
    "score": "COALESCE(score, 0) DESC, first_seen_at DESC",
    "neu": "first_seen_at DESC, COALESCE(score, 0) DESC",
    "gesehen": "last_seen_at DESC, COALESCE(score, 0) DESC",
    "ort": "COALESCE(NULLIF(location, ''), 'zzz') COLLATE NOCASE ASC, COALESCE(score, 0) DESC",
    "status": "COALESCE(status_changed_at, updated_at) DESC",
}


_JOB_LIST_COLUMNS = "id,title,company,location,url,source,score,status,published_at,first_seen_at,last_seen_at,updated_at"


@app.get("/api/jobs")
def list_jobs(
    status: JobStatus | None = None,
    q: str | None = Query(default=None, max_length=200),
    min_score: int | None = Query(default=None, ge=0, le=100),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    sort: Literal["score", "neu", "gesehen", "ort", "status"] = "score",
    compact: bool = False,
) -> dict[str, Any]:
    # compact lässt Beschreibung, Notizen und Rohdaten weg – die Liste in der Oberfläche braucht sie nicht.
    columns = _JOB_LIST_COLUMNS if compact else "*"
    clauses: list[str] = []
    params: list[Any] = []
    if status:
        clauses.append("status = ?")
        params.append(status)
    if q:
        clauses.append("(title LIKE ? OR company LIKE ? OR location LIKE ?)")
        term = f"%{q}%"
        params.extend([term, term, term])
    if min_score is not None:
        clauses.append("COALESCE(score, 0) >= ?")
        params.append(min_score)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with connect() as db:
        total = db.execute(f"SELECT COUNT(*) FROM jobs {where}", params).fetchone()[0]
        rows = db.execute(
            f"SELECT {columns} FROM jobs {where} ORDER BY {_JOB_ORDER[sort]} LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ).fetchall()
    return {"items": [dict(row) for row in rows], "total": total, "limit": limit, "offset": offset}


@app.post("/api/jobs", status_code=201)
def create_job(payload: JobCreate) -> dict[str, Any]:
    now = now_iso()
    job_id = str(uuid4())
    data = payload.model_dump()
    with connect() as db:
        db.execute(
            """INSERT INTO jobs
            (id,title,company,location,url,source,description,salary_min,salary_max,remote_type,score,base_score,
             status,notes,published_at,first_seen_at,last_seen_at,created_at,updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,'neu','',?,?,?,?,?)""",
            (job_id, data["title"], data["company"], data["location"], data["url"], data["source"],
             data["description"], data["salary_min"], data["salary_max"], data["remote_type"],
             data["score"], data["score"], data["published_at"], now, now, now, now),
        )
        row = db.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    return dict(row)


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str) -> dict[str, Any]:
    with connect() as db:
        row = db.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        profile_row = db.execute("SELECT data_json FROM profile WHERE id = 1").fetchone()
        rule_rows = db.execute("SELECT id, data_json FROM search_rules ORDER BY id").fetchall()
    if row is None:
        raise HTTPException(status_code=404, detail="Stelle nicht gefunden")

    job = dict(row)
    with connect() as db:
        job["status_history"] = [
            dict(event)
            for event in db.execute(
                "SELECT status, previous, at FROM job_status_events WHERE job_id = ? ORDER BY at, id",
                (job_id,),
            ).fetchall()
        ]
    imported = imported_details(job.get("import_json"))
    if job.get("imported_score") is not None:
        # Importierte Stellen behalten die Bewertung des bisherigen Jobradar, ohne Neuberechnung.
        breakdown = [{
            "label": "Übernommene Bewertung",
            "points": int(job["imported_score"]),
            "detail": "Punkte aus dem bisherigen Jobradar, unverändert übernommen",
        }]
        learning_adjustment = (
            int(job["score"]) - int(job["base_score"])
            if job.get("score") is not None and job.get("base_score") is not None
            else 0
        )
        if learning_adjustment:
            breakdown.append({
                "label": "Lernanpassung",
                "points": learning_adjustment,
                "detail": "Aus deinen gemerkten und verworfenen Stellen abgeleitet",
            })
        job["score_breakdown"] = breakdown
        job["calculated_base_score"] = None
        job["learning_adjustment"] = learning_adjustment
        job["imported"] = imported
        return job

    profile = json.loads(profile_row["data_json"]) if profile_row else {}
    rules = [{"id": item["id"], "data": json.loads(item["data_json"])} for item in rule_rows]
    evaluation = evaluate_vacancy_detailed(job, profile, rules)
    breakdown = evaluation["breakdown"]

    # Gespeicherte Basiswerte können aus einer früheren Profil- oder Regelversion stammen.
    # Die aktuelle Erklärung wird nachvollziehbar mit diesem gespeicherten Wert abgeglichen.
    stored_base_score = job.get("base_score")
    current_score = job.get("score")
    calculated_base_score = evaluation["score"]
    if stored_base_score is not None:
        reconciliation = int(stored_base_score) - int(calculated_base_score)
        if reconciliation:
            breakdown.append({
                "label": "Abweichung zum gespeicherten Basiswert",
                "points": reconciliation,
                "detail": "Das aktuelle Profil oder die Bewertungsregeln weichen von der ursprünglichen Bewertung ab",
            })
    learning_adjustment = (
        int(current_score) - int(stored_base_score)
        if current_score is not None and stored_base_score is not None
        else 0
    )
    if learning_adjustment:
        breakdown.append({
            "label": "Lernanpassung",
            "points": learning_adjustment,
            "detail": "Aus deinen gemerkten und verworfenen Stellen abgeleitet",
        })

    job["score_breakdown"] = breakdown
    job["calculated_base_score"] = calculated_base_score
    job["learning_adjustment"] = learning_adjustment
    job["imported"] = imported
    return job


@app.post("/api/import")
def import_export(
    payload: dict[str, Any] = Body(...),
    dry_run: bool = Query(default=True),
    overwrite_profile: bool = Query(default=False),
) -> Any:
    """Prüft einen Jobradar-Export (Standard) oder übernimmt ihn bei ``dry_run=false``."""
    with connect() as db:
        report = run_import(db, payload, dry_run=dry_run, overwrite_profile=overwrite_profile, now=now_iso())
    if not dry_run and report["errors"]:
        return JSONResponse(status_code=422, content=report)
    return report


@app.get("/api/imports")
def list_imports() -> dict[str, Any]:
    with connect() as db:
        rows = db.execute(
            "SELECT id, imported_at, source_type, export_created, content_sha256, report_json FROM imports ORDER BY id DESC"
        ).fetchall()
        archived = db.execute("SELECT COUNT(*) FROM import_archive").fetchone()[0]
    items = []
    for row in rows:
        report = json.loads(row["report_json"])
        items.append({
            "id": row["id"],
            "imported_at": row["imported_at"],
            "source_type": row["source_type"],
            "export_created": row["export_created"],
            "content_sha256": row["content_sha256"],
            "collections": report.get("collections", {}),
            "warnings": report.get("warnings", []),
        })
    return {"items": items, "archived_documents": archived}


@app.patch("/api/jobs/{job_id}")
def update_job(job_id: str, payload: JobPatch) -> dict[str, Any]:
    changes = payload.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(status_code=400, detail="Keine Änderungen übergeben")
    if all(value is None for value in changes.values()):
        raise HTTPException(status_code=400, detail="Änderungswerte dürfen nicht null sein")
    now = now_iso()
    changes["updated_at"] = now
    with connect() as db:
        current = db.execute("SELECT status FROM jobs WHERE id = ?", (job_id,)).fetchone()
        status_changed = current is not None and "status" in changes and changes["status"] != current["status"]
        if status_changed:
            changes["status_changed_at"] = now
            db.execute(
                "INSERT INTO job_status_events (job_id, status, previous, at) VALUES (?, ?, ?, ?)",
                (job_id, changes["status"], current["status"], now),
            )
        assignments = ", ".join(f"{key} = ?" for key in changes)
        cursor = db.execute(
            f"UPDATE jobs SET {assignments} WHERE id = ?",
            [*changes.values(), job_id],
        )
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="Stelle nicht gefunden")
        if "status" in changes:
            _apply_learning_scores(db)
        row = db.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    return dict(row)


def _learning_terms(text: str | None) -> set[str]:
    import re
    stop = {"und", "oder", "der", "die", "das", "mit", "für", "von", "auf", "the", "and", "with", "senior", "junior"}
    return {word for word in re.findall(r"[a-zA-ZäöüÄÖÜß0-9+#.-]{3,}", (text or "").lower()) if word not in stop}


def _apply_learning_scores(db: Any) -> None:
    """Berechnet die Punkte neu aus unveränderlichen Basiswerten und ausdrücklichem Feedback."""
    examples = db.execute(
        "SELECT title, description, status FROM jobs WHERE status IN ('gemerkt','verworfen')"
    ).fetchall()
    positive: set[str] = set()
    negative: set[str] = set()
    for example in examples:
        terms = _learning_terms(f"{example['title'] or ''} {example['description'] or ''}")
        (positive if example["status"] == "gemerkt" else negative).update(terms)
    rows = db.execute("SELECT id,title,description,score,base_score,status FROM jobs").fetchall()
    for row in rows:
        if row["status"] in ("gemerkt", "verworfen"):
            continue
        terms = _learning_terms(f"{row['title'] or ''} {row['description'] or ''}")
        pos = len(terms & positive)
        neg = len(terms & negative)
        adjustment = max(-15, min(15, (pos - neg) * 2))
        base = row["base_score"] if row["base_score"] is not None else row["score"]
        if base is not None:
            db.execute("UPDATE jobs SET score = ? WHERE id = ?", (max(0, min(100, base + adjustment)), row["id"]))


@app.get("/api/profile")
def get_profile() -> dict[str, Any]:
    with connect() as db:
        row = db.execute("SELECT data_json, updated_at FROM profile WHERE id = 1").fetchone()
    if row is None:
        return {"data": {}, "updated_at": None}
    return {"data": json.loads(row["data_json"]), "updated_at": row["updated_at"]}


@app.put("/api/profile")
def save_profile(payload: ProfileUpdate) -> dict[str, Any]:
    updated = now_iso()
    with connect() as db:
        db.execute(
            """INSERT INTO profile (id, data_json, updated_at) VALUES (1, ?, ?)
            ON CONFLICT(id) DO UPDATE SET data_json = excluded.data_json, updated_at = excluded.updated_at""",
            (json.dumps(payload.data, ensure_ascii=False), updated),
        )
    return {"data": payload.data, "updated_at": updated}


@app.get("/api/rules")
def list_rules() -> dict[str, list[dict[str, Any]]]:
    with connect() as db:
        rows = db.execute("SELECT id, data_json, updated_at FROM search_rules ORDER BY id").fetchall()
    return {"items": [{"id": row["id"], "data": json.loads(row["data_json"]), "updated_at": row["updated_at"]} for row in rows]}


@app.put("/api/rules/{rule_id}")
def save_rule(rule_id: str, payload: RuleUpdate) -> dict[str, Any]:
    if not rule_id.strip() or len(rule_id) > 100:
        raise HTTPException(status_code=400, detail="Ungültige Regel-ID")
    updated = now_iso()
    with connect() as db:
        db.execute(
            """INSERT INTO search_rules (id, data_json, updated_at) VALUES (?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET data_json = excluded.data_json, updated_at = excluded.updated_at""",
            (rule_id, json.dumps(payload.data, ensure_ascii=False), updated),
        )
    return {"id": rule_id, "data": payload.data, "updated_at": updated}


class RunCreate(BaseModel):
    started_at: str | None = None


class RunFinish(BaseModel):
    status: Literal["success", "partial", "failed"]
    jobs_found: int = Field(default=0, ge=0)
    jobs_new: int = Field(default=0, ge=0)
    error_summary: str | None = Field(default=None, max_length=2000)


@app.get("/api/overview")
def overview() -> dict[str, Any]:
    with connect() as db:
        counts = {
            row["status"]: row["count"]
            for row in db.execute("SELECT status, COUNT(*) AS count FROM jobs GROUP BY status")
        }
        total = sum(counts.values())
        average = db.execute("SELECT AVG(score) FROM jobs WHERE score IS NOT NULL").fetchone()[0]
        latest_run = db.execute(
            "SELECT * FROM runs ORDER BY id DESC LIMIT 1"
        ).fetchone()
        recent_jobs = db.execute(
            "SELECT id, title, company, location, score, status, first_seen_at FROM jobs ORDER BY first_seen_at DESC LIMIT 5"
        ).fetchall()
    return {
        "jobs_total": total,
        "jobs_by_status": counts,
        "average_score": round(average, 1) if average is not None else None,
        "latest_run": dict(latest_run) if latest_run else None,
        "recent_jobs": [dict(row) for row in recent_jobs],
    }


@app.get("/api/runs")
def list_runs(limit: int = Query(default=20, ge=1, le=100)) -> dict[str, Any]:
    with connect() as db:
        rows = db.execute(
            "SELECT * FROM runs ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    return {"items": [dict(row) for row in rows]}


@app.post("/api/runs", status_code=201)
def create_run(payload: RunCreate) -> dict[str, Any]:
    started = payload.started_at or now_iso()
    with connect() as db:
        cursor = db.execute(
            "INSERT INTO runs (started_at, status) VALUES (?, 'running')",
            (started,),
        )
        row = db.execute("SELECT * FROM runs WHERE id = ?", (cursor.lastrowid,)).fetchone()
    return dict(row)


@app.post("/api/runs/{run_id}/finish")
def finish_run(run_id: int, payload: RunFinish) -> dict[str, Any]:
    finished = now_iso()
    with connect() as db:
        cursor = db.execute(
            """UPDATE runs SET finished_at = ?, status = ?, jobs_found = ?,
            jobs_new = ?, error_summary = ? WHERE id = ? AND status = 'running'""",
            (finished, payload.status, payload.jobs_found, payload.jobs_new,
             payload.error_summary, run_id),
        )
        if cursor.rowcount == 0:
            exists = db.execute("SELECT 1 FROM runs WHERE id = ?", (run_id,)).fetchone()
            if exists is None:
                raise HTTPException(status_code=404, detail="Suchlauf nicht gefunden")
            raise HTTPException(status_code=409, detail="Suchlauf wurde bereits abgeschlossen")
        row = db.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
    return dict(row)


class SourceUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=200)
    source_type: Literal["web", "api", "email", "manual"] = "web"
    base_url: str | None = Field(default=None, max_length=2000)
    enabled: bool = True
    queries: list[str] = Field(default_factory=list, max_length=100)
    config: dict[str, Any] = Field(default_factory=dict)


@app.get("/api/sources")
def list_sources() -> dict[str, Any]:
    with connect() as db:
        rows = db.execute(
            "SELECT * FROM job_sources ORDER BY enabled DESC, name COLLATE NOCASE"
        ).fetchall()
    return {
        "items": [
            {
                "id": row["id"],
                "name": row["name"],
                "source_type": row["source_type"],
                "base_url": row["base_url"],
                "enabled": bool(row["enabled"]),
                # Abgefragt wird nur, wofür es einen Adapter gibt; alles andere ist eine Merkliste.
                "searchable": row["id"] in SOURCE_ADAPTERS and row["source_type"] == "api",
                "queries": json.loads(row["query_json"]),
                "config": json.loads(row["config_json"]),
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            }
            for row in rows
        ],
        "supported": sorted(SOURCE_ADAPTERS),
    }


def _upsert_source(db: Any, source_id: str, payload: SourceUpdate, updated: str) -> None:
    db.execute(
        """INSERT INTO job_sources
        (id, name, source_type, base_url, enabled, query_json, config_json, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
        name=excluded.name, source_type=excluded.source_type, base_url=excluded.base_url,
        enabled=excluded.enabled, query_json=excluded.query_json,
        config_json=excluded.config_json, updated_at=excluded.updated_at""",
        (
            source_id, payload.name, payload.source_type, payload.base_url,
            int(payload.enabled), json.dumps(payload.queries, ensure_ascii=False),
            json.dumps(payload.config, ensure_ascii=False), updated, updated,
        ),
    )


@app.put("/api/sources/{source_id}")
def save_source(source_id: str, payload: SourceUpdate) -> dict[str, Any]:
    if not source_id.strip() or len(source_id) > 100:
        raise HTTPException(status_code=400, detail="Ungültige Quellen-ID")
    updated = now_iso()
    with connect() as db:
        _upsert_source(db, source_id, payload, updated)
    return {
        "id": source_id,
        **payload.model_dump(),
        "updated_at": updated,
    }


@app.delete("/api/rules/{rule_id}", status_code=204)
def delete_rule(rule_id: str) -> None:
    with connect() as db:
        cursor = db.execute("DELETE FROM search_rules WHERE id = ?", (rule_id,))
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="Regel nicht gefunden")


@app.delete("/api/sources/{source_id}", status_code=204)
def delete_source(source_id: str) -> None:
    with connect() as db:
        cursor = db.execute("DELETE FROM job_sources WHERE id = ?", (source_id,))
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="Quelle nicht gefunden")


def _source_settings(source: Any, profile: dict[str, Any]) -> dict[str, Any]:
    """Suchbegriffe und Optionen einer Quelle, ersatzweise aus dem Profil."""
    queries = json.loads(source["query_json"]) or profile.get("roles", [])
    config = json.loads(source["config_json"])
    radius = config.get("radius_km", profile.get("radius_km", 50))
    return {
        "queries": queries,
        "config": config,
        "location": config.get("location") or profile.get("location"),
        "radius_km": int(radius) if radius is not None else None,
    }


def _search_karriere_nrw(source: Any, profile: dict[str, Any], known_ids: set[str]) -> list[dict]:
    settings = _source_settings(source, profile)
    return search_vacancies(
        terms=settings["queries"],
        location=settings["location"],
        radius_km=settings["radius_km"],
        limit=int(settings["config"].get("limit", 50)),
    )


def _search_arbeitsagentur(source: Any, profile: dict[str, Any], known_ids: set[str]) -> list[dict]:
    settings = _source_settings(source, profile)
    config = settings["config"]
    return search_arbeitsagentur(
        terms=settings["queries"],
        location=settings["location"],
        radius_km=settings["radius_km"],
        include_remote=bool(config.get("include_remote", profile.get("nationwide_remote", False))),
        days=int(config.get("days", 7)),
        limit=int(config.get("limit", 150)),
        max_details=int(config.get("max_details", 40)),
        exclude_temp_agencies=bool(config.get("exclude_temp_agencies", False)),
        known_ids=known_ids,
    )


def _search_bund(source: Any, profile: dict[str, Any], known_ids: set[str]) -> list[dict]:
    settings = _source_settings(source, profile)
    return search_bund(
        terms=settings["queries"],
        location=settings["location"],
        radius_km=settings["radius_km"],
        limit=int(settings["config"].get("limit", 150)),
    )


# Quellen mit funktionierendem Adapter. Andere aktivierte Quellen gelten als übersprungen.
SOURCE_ADAPTERS: dict[str, Any] = {
    "karriere-nrw": _search_karriere_nrw,
    "arbeitsagentur": _search_arbeitsagentur,
    "bund": _search_bund,
}


# ---------- Einrichtungsdatei ----------
# Im eigenständigen Betrieb lassen sich Suchprofil, Quellen und Bewertungsregeln als Datei
# vorgeben: data/einrichtung.json wird beim Start einmal übernommen und danach umbenannt.
SETUP_FILE_NAME = "einrichtung.json"
SETUP_SECTIONS = {"profil", "quellen", "regeln"}


def setup_file_path() -> str:
    return os.environ.get("JOBRADAR_SETUP_FILE") or os.path.join(
        os.path.dirname(database_path()), SETUP_FILE_NAME
    )


def _valid_id(value: Any) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 100:
        raise ValueError(f"Ungültige ID: {value!r}")
    return value.strip()


def apply_setup_file(path: str | None = None) -> dict[str, Any] | None:
    """Übernimmt Suchprofil, Quellen und Regeln aus der Einrichtungsdatei, falls vorhanden.

    Alles oder nichts: Ist die Datei fehlerhaft, bleibt sie liegen und nichts wird geändert.
    Danach heißt sie ``einrichtung.json.uebernommen-<Zeit>``, damit ein Neustart sie nicht
    erneut anwendet. Ein vorhandenes Suchprofil wird ersetzt, Quellen und Regeln mit
    derselben ID werden aktualisiert, alle anderen bleiben unverändert.
    """
    path = path or setup_file_path()
    if not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        if not isinstance(data, dict):
            raise ValueError("Die Datei muss ein JSON-Objekt enthalten")
        unknown = sorted(set(data) - SETUP_SECTIONS)
        if unknown:
            raise ValueError(f"Unbekannte Abschnitte: {', '.join(unknown)}")
        profile = ProfileUpdate(data=data["profil"]) if "profil" in data else None
        sources = [
            (_valid_id(item.get("id")), SourceUpdate(**{k: v for k, v in item.items() if k != "id"}))
            for item in data.get("quellen", [])
        ]
        rules = [
            (_valid_id(item.get("id")), RuleUpdate(data=item.get("data")))
            for item in data.get("regeln", [])
        ]
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        # ValidationError von pydantic ist ein ValueError.
        _LOGGER.error("Einrichtungsdatei %s nicht übernommen: %s", path, exc)
        return {"applied": False, "error": str(exc)}

    updated = now_iso()
    with connect() as db:
        if profile is not None:
            db.execute(
                """INSERT INTO profile (id, data_json, updated_at) VALUES (1, ?, ?)
                ON CONFLICT(id) DO UPDATE SET data_json = excluded.data_json, updated_at = excluded.updated_at""",
                (json.dumps(profile.data, ensure_ascii=False), updated),
            )
        for source_id, source in sources:
            _upsert_source(db, source_id, source, updated)
        for rule_id, rule in rules:
            db.execute(
                """INSERT INTO search_rules (id, data_json, updated_at) VALUES (?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET data_json = excluded.data_json, updated_at = excluded.updated_at""",
                (rule_id, json.dumps(rule.data, ensure_ascii=False), updated),
            )
    done = f"{path}.uebernommen-{datetime.now():%Y%m%d-%H%M%S}"
    os.replace(path, done)
    summary = {
        "applied": True,
        "profile": profile is not None,
        "sources": [source_id for source_id, _ in sources],
        "rules": [rule_id for rule_id, _ in rules],
        "file": done,
    }
    _LOGGER.info(
        "Einrichtungsdatei übernommen: Suchprofil %s, Quellen %s, Regeln %s",
        "ersetzt" if summary["profile"] else "unverändert",
        ", ".join(summary["sources"]) or "keine", ", ".join(summary["rules"]) or "keine",
    )
    return summary

_search_lock = threading.Lock()


class SearchAlreadyRunning(RuntimeError):
    """Ein Suchlauf ist im Gang; ein zweiter würde Anfragen doppelt stellen."""


def perform_search_run(trigger: str = "manual") -> dict[str, Any]:
    """Durchsucht alle unterstützten, aktivierten Quellen einmal und speichert die Stellen.

    Genutzt vom Knopf in der Übersicht und vom täglichen Zeitplan. Es läuft
    immer nur ein Lauf: Ein zweiter Aufruf wirft ``SearchAlreadyRunning``.
    """
    if not _search_lock.acquire(blocking=False):
        raise SearchAlreadyRunning("Es läuft bereits ein Suchlauf")
    try:
        return _search_run(trigger)
    finally:
        _search_lock.release()


def _search_run(trigger: str) -> dict[str, Any]:
    with connect() as db:
        profile_row = db.execute("SELECT data_json FROM profile WHERE id = 1").fetchone()
        profile = json.loads(profile_row["data_json"]) if profile_row else {}
        rule_rows = db.execute("SELECT id, data_json FROM search_rules ORDER BY id").fetchall()
        rules = [{"id": row["id"], "data": json.loads(row["data_json"])} for row in rule_rows]
        sources = db.execute(
            "SELECT * FROM job_sources WHERE enabled = 1 ORDER BY name COLLATE NOCASE"
        ).fetchall()
        known_ids = {row["id"] for row in db.execute("SELECT id FROM jobs")}

    started = now_iso()
    with connect() as db:
        cursor = db.execute(
            "INSERT INTO runs (started_at, status, note) VALUES (?, 'running', ?)",
            (started, "Täglicher Suchlauf" if trigger == "schedule" else None),
        )
        run_id = cursor.lastrowid

    found_total = 0
    new_total = 0
    new_ids: list[str] = []
    errors: list[str] = []
    supported_sources = [
        source for source in sources
        if source["id"] in SOURCE_ADAPTERS and source["source_type"] == "api"
    ]
    skipped_sources = [
        {"id": source["id"], "name": source["name"], "source_type": source["source_type"]}
        for source in sources
        if source not in supported_sources
    ]
    for source in supported_sources:
        try:
            config = json.loads(source["config_json"])
            min_score = int(config.get("min_score", 0) or 0)
            vacancies = SOURCE_ADAPTERS[source["id"]](source, profile, known_ids)
            now = now_iso()
            with connect() as db:
                for vacancy in vacancies:
                    score, excluded = evaluate_vacancy(vacancy, profile, rules)
                    if excluded:
                        continue
                    exists = db.execute(
                        "SELECT id, imported_score FROM jobs WHERE id = ?", (vacancy["id"],)
                    ).fetchone()
                    duplicate = None
                    if exists is None and vacancy.get("url"):
                        # Dieselbe Anzeige unter anderer ID, z. B. aus dem bisherigen
                        # Jobradar übernommen: diesen Eintrag behalten, keinen zweiten anlegen.
                        duplicate = db.execute(
                            "SELECT id FROM jobs WHERE url = ? LIMIT 1", (vacancy["url"],)
                        ).fetchone()
                    if duplicate is not None or (exists is not None and exists["imported_score"] is not None):
                        found_total += 1
                        db.execute(
                            "UPDATE jobs SET last_seen_at=? WHERE id=?",
                            (now, (duplicate or exists)["id"]),
                        )
                        continue
                    if exists is None:
                        if score < min_score:
                            continue
                        found_total += 1
                        new_total += 1
                        new_ids.append(vacancy["id"])
                        known_ids.add(vacancy["id"])
                        db.execute(
                            """INSERT INTO jobs
                            (id,title,company,location,url,source,description,salary_min,salary_max,
                             remote_type,score,base_score,status,notes,
                             published_at,first_seen_at,last_seen_at,created_at,updated_at,raw_json)
                            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,'neu','',?,?,?,?,?,?)""",
                            (
                                vacancy["id"], vacancy["title"], vacancy.get("company"),
                                vacancy.get("location"), vacancy.get("url"), vacancy.get("source"),
                                vacancy.get("description"), vacancy.get("salary_min"),
                                vacancy.get("salary_max"), vacancy.get("remote_type"),
                                score, score, vacancy.get("published_at"), now, now,
                                now, now, json.dumps(vacancy.get("raw", {}), ensure_ascii=False),
                            ),
                        )
                    else:
                        found_total += 1
                        # Ein Treffer ohne Details (schon bekannt, daher nicht erneut abgefragt)
                        # darf die gespeicherte Beschreibung nicht löschen, die Punkte nicht senken.
                        if vacancy.get("description"):
                            db.execute(
                                """UPDATE jobs SET title=?,company=?,location=?,url=?,source=?,description=?,
                                base_score=?,score=CASE WHEN status IN ('gemerkt','verworfen') THEN score ELSE ? END,
                                published_at=?,last_seen_at=?,updated_at=?,raw_json=? WHERE id=?""",
                                (
                                    vacancy["title"], vacancy.get("company"), vacancy.get("location"),
                                    vacancy.get("url"), vacancy.get("source"), vacancy["description"],
                                    score, score, vacancy.get("published_at"), now, now,
                                    json.dumps(vacancy.get("raw", {}), ensure_ascii=False), vacancy["id"],
                                ),
                            )
                        else:
                            db.execute(
                                "UPDATE jobs SET last_seen_at=? WHERE id=?", (now, vacancy["id"])
                            )
        except Exception as exc:  # eine Quelle mit Fehler hält die anderen nicht auf
            errors.append(f"{source['name']}: {exc}")

    with connect() as db:
        _apply_learning_scores(db)

    status = "failed" if errors and found_total == 0 else ("partial" if errors or skipped_sources else "success")
    error_summary = "; ".join(errors)[:2000] if errors else None
    with connect() as db:
        db.execute(
            "UPDATE runs SET finished_at=?,status=?,jobs_found=?,jobs_new=?,error_summary=?,sources=? WHERE id=?",
            (
                now_iso(), status, found_total, new_total, error_summary,
                ", ".join(source["name"] for source in supported_sources) or None, run_id,
            ),
        )
        row = db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        new_jobs = []
        if new_ids:
            marks = ",".join("?" for _ in new_ids)
            new_jobs = [
                dict(job) for job in db.execute(
                    f"SELECT id,title,company,location,score FROM jobs WHERE id IN ({marks}) "
                    "ORDER BY score DESC, title COLLATE NOCASE",
                    new_ids,
                )
            ]
    return {
        "run": dict(row),
        "sources_checked": len(supported_sources),
        "sources_skipped": skipped_sources,
        "errors": errors,
        "new_jobs": new_jobs,
    }


@app.post("/api/search/run", status_code=200)
def run_enabled_search() -> dict[str, Any]:
    """Fragt die unterstützten öffentlichen Quellen ab, speichert die vereinheitlichten Stellen."""
    try:
        return perform_search_run("manual")
    except SearchAlreadyRunning as err:
        raise HTTPException(status_code=409, detail=str(err)) from err
