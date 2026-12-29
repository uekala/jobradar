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
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from . import notices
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
from .listing import posting_key, refresh_jobs, same_place, update_visibility
from .offline import check_offline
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
from .sources.adzuna import search_vacancies as search_adzuna
from .sources.arbeitsagentur import search_vacancies as search_arbeitsagentur
from .sources.karriere_nrw import search_vacancies
from .sources.personio import company_host
from .sources.personio import search_vacancies as search_personio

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
    retire_sources()
    close_interrupted_runs()
    refresh_stored_jobs()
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
    version="0.14.0",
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
    # Der Abruf der Mitteilungen hat einen eigenen Schlüssel und prüft ihn selbst.
    if bearer and request.url.path == "/api/notices/new" and request.method == "GET":
        request.state.login_recent = recent
        return await call_next(request)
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
    application_deadline: date | None = None


class JobPatch(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    status: JobStatus | None = None
    notes: str | None = Field(default=None, max_length=10000)
    score: int | None = Field(default=None, ge=0, le=100)


class ProfileUpdate(BaseModel):
    data: dict[str, Any]


class RuleUpdate(BaseModel):
    data: dict[str, Any]


# Die Oberfläche liegt als drei Dateien neben dem Code: Gerüst, Stil und Skript.
# Beim Start werden sie zu einer Seite zusammengesetzt und so in einer Antwort
# ausgeliefert – das hält Ingress, Anmeldung und Kompression unverändert.
_STATIC = Path(__file__).parent / "static"


def _load_page() -> str:
    def read(name: str) -> str:
        return (_STATIC / name).read_text(encoding="utf-8")

    return read("index.html").replace("{{CSS}}", read("app.css")).replace("{{JS}}", read("app.js"))


_PAGE = _load_page()


@app.get("/", response_class=HTMLResponse)
def dashboard() -> str:
    return _PAGE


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


class NoticeSwitch(BaseModel):
    enabled: bool


@app.put("/api/notices")
def switch_notices(payload: NoticeSwitch, request: Request) -> dict[str, Any]:
    """Mitteilungen dieses Handys ein- oder ausschalten; beim Einschalten kommt der Schlüssel für den Abruf."""
    with connect() as db:
        # Ohne Passwort der Oberfläche prüft die Anmeldung kein Token, dann hier.
        device_id = getattr(request.state, "device_id", None) or device_for_token(
            db, _bearer_token(request.headers.get("authorization")), now_iso()
        )
        if not device_id:
            raise HTTPException(status_code=400, detail="Nur für gekoppelte Handys.")
        if payload.enabled:
            return {"enabled": True, **notices.turn_on(db, device_id)}
        notices.turn_off(db, device_id)
    return {"enabled": False}


@app.get("/api/notices/new")
def new_notices(request: Request, after: int = Query(default=0, ge=0, le=2**53)) -> Any:
    """Was seit ``after`` neu ist. Meldet sich mit dem Schlüssel aus ``PUT /api/notices`` an."""
    with connect() as db:
        if notices.phone_for(db, _bearer_token(request.headers.get("authorization"))):
            return notices.pull(db, after)
    recent = getattr(request.state, "login_recent", None)
    if recent is not None:
        _note_login_failure(request.client.host if request.client else "", recent, time.monotonic())
    # Am Kopf erkennt die App, dass wirklich Jobradar ablehnt und nicht ein fremdes Gerät unter derselben Adresse.
    return JSONResponse(
        {"detail": "Mitteilungen sind für dieses Handy aus."}, status_code=401, headers={"X-Notices": "off"}
    )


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


_JOB_LIST_COLUMNS = "id,title,company,location,url,source,score,status,published_at,first_seen_at,last_seen_at,updated_at,hidden,offline_at,application_deadline"
_DUPLICATE_COUNT = "(SELECT COUNT(*) FROM jobs d WHERE d.duplicate_of = jobs.id) AS duplicate_count"


@app.get("/api/jobs")
def list_jobs(
    status: JobStatus | None = None,
    q: str | None = Query(default=None, max_length=200),
    min_score: int | None = Query(default=None, ge=0, le=100),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    sort: Literal["score", "neu", "gesehen", "ort", "status"] = "score",
    compact: bool = False,
    hidden: bool = False,
) -> dict[str, Any]:
    # compact lässt Beschreibung, Notizen und Rohdaten weg – die Liste in der Oberfläche braucht sie nicht.
    columns = _JOB_LIST_COLUMNS if compact else "*"
    # hidden=true zeigt nur, was ausgeblendet ist: Stellen unter den Mindestpunkten, Dubletten und Abgelaufenes.
    clauses: list[str] = ["hidden IS NOT NULL" if hidden else "hidden IS NULL"]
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
    where = f"WHERE {' AND '.join(clauses)}"
    with connect() as db:
        total = db.execute(f"SELECT COUNT(*) FROM jobs {where}", params).fetchone()[0]
        rows = db.execute(
            f"SELECT {columns}, {_DUPLICATE_COUNT} FROM jobs {where} ORDER BY {_JOB_ORDER[sort]} LIMIT ? OFFSET ?",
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
             status,notes,published_at,application_deadline,first_seen_at,last_seen_at,created_at,updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,'neu','',?,?,?,?,?,?)""",
            (job_id, data["title"], data["company"], data["location"], data["url"], data["source"],
             data["description"], data["salary_min"], data["salary_max"], data["remote_type"],
             data["score"], data["score"], data["published_at"],
             payload.application_deadline and payload.application_deadline.isoformat(), now, now, now, now),
        )
        update_visibility(db)
        row = db.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    return dict(row)


@app.get("/api/jobs/{job_id:path}")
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
        job["duplicates"] = [
            dict(other)
            for other in db.execute(
                """SELECT id, title, company, location, url, source, first_seen_at, offline_at, application_deadline
                FROM jobs
                WHERE id != ? AND (duplicate_of = ? OR id = ? OR duplicate_of = ?) ORDER BY first_seen_at DESC, id""",
                (job_id, job_id, job["duplicate_of"], job["duplicate_of"]),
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


@app.patch("/api/jobs/{job_id:path}")
def update_job(job_id: str, payload: JobPatch) -> dict[str, Any]:
    changes = payload.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(status_code=400, detail="Keine Änderungen übergeben")
    # null heißt „unverändert“: Leere Werte dürfen nie in Status, Notiz oder Punkte gelangen.
    changes = {key: value for key, value in changes.items() if value is not None}
    if not changes:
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
            update_visibility(db)
        row = db.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    return dict(row)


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
        refresh_jobs(db)
    return {"data": payload.data, "updated_at": updated}


@app.get("/api/rules")
def list_rules() -> dict[str, list[dict[str, Any]]]:
    with connect() as db:
        rows = db.execute("SELECT id, data_json, updated_at FROM search_rules ORDER BY id").fetchall()
    return {"items": [{"id": row["id"], "data": json.loads(row["data_json"]), "updated_at": row["updated_at"]} for row in rows]}


@app.put("/api/rules/{rule_id:path}")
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
        refresh_jobs(db)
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
            for row in db.execute("SELECT status, COUNT(*) AS count FROM jobs WHERE hidden IS NULL GROUP BY status")
        }
        hidden = db.execute("SELECT COUNT(*) FROM jobs WHERE hidden IS NOT NULL").fetchone()[0]
        total = sum(counts.values())
        average = db.execute("SELECT AVG(score) FROM jobs WHERE score IS NOT NULL AND hidden IS NULL").fetchone()[0]
        latest_run = db.execute(
            "SELECT * FROM runs ORDER BY id DESC LIMIT 1"
        ).fetchone()
        recent_jobs = db.execute(
            "SELECT id, title, company, location, score, status, first_seen_at FROM jobs WHERE hidden IS NULL ORDER BY first_seen_at DESC LIMIT 5"
        ).fetchall()
    return {
        "jobs_total": total,
        "jobs_hidden": hidden,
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


# Zugangsdaten in der Konfiguration einer Quelle verlassen den Dienst nie: Die API zeigt sie als
# MASKED_SECRET, und wer diesen Wert zurückschickt, behält den gespeicherten.
SECRET_CONFIG_KEYS = ("app_key",)
MASKED_SECRET = "***"


def _masked_config(config: dict[str, Any]) -> dict[str, Any]:
    return {key: MASKED_SECRET if key in SECRET_CONFIG_KEYS and value else value for key, value in config.items()}


def _with_stored_secrets(db: Any, source_id: str, config: dict[str, Any]) -> dict[str, Any]:
    masked = [key for key in SECRET_CONFIG_KEYS if config.get(key) == MASKED_SECRET]
    if not masked:
        return config
    row = db.execute("SELECT config_json FROM job_sources WHERE id = ?", (source_id,)).fetchone()
    stored = json.loads(row["config_json"]) if row else {}
    merged = {key: value for key, value in config.items() if key not in masked}
    merged.update({key: stored[key] for key in masked if stored.get(key)})
    return merged


def _check_source(source_id: str, payload: SourceUpdate, config: dict[str, Any]) -> None:
    """Eingaben prüfen, die sonst erst beim nächsten Suchlauf auffallen würden."""
    if payload.source_type != "api":
        return
    if source_id == "adzuna" and payload.enabled and not (_option(config, "app_id") and _option(config, "app_key")):
        raise HTTPException(status_code=400, detail="Für Adzuna fehlen App-ID und App-Key (kostenlos auf developer.adzuna.com)")
    if source_id == "personio":
        companies = _companies(config)
        if payload.enabled and not companies:
            raise HTTPException(status_code=400, detail="Für Personio fehlt mindestens eine Firma")
        if len(companies) > 50:
            raise HTTPException(status_code=400, detail="Höchstens 50 Firmen")
        for company in companies:
            try:
                company_host(company)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from None


def _option(config: dict[str, Any], key: str) -> str:
    return str(config.get(key) or "").strip()


def _companies(config: dict[str, Any]) -> list[str]:
    value = config.get("companies")
    return [item.strip() for item in value if isinstance(item, str) and item.strip()] if isinstance(value, list) else []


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
                "config": _masked_config(json.loads(row["config_json"])),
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
            json.dumps(_with_stored_secrets(db, source_id, payload.config), ensure_ascii=False), updated, updated,
        ),
    )


@app.put("/api/sources/{source_id:path}")
def save_source(source_id: str, payload: SourceUpdate) -> dict[str, Any]:
    if not source_id.strip() or len(source_id) > 100:
        raise HTTPException(status_code=400, detail="Ungültige Quellen-ID")
    updated = now_iso()
    with connect() as db:
        _check_source(source_id, payload, _with_stored_secrets(db, source_id, payload.config))
        _upsert_source(db, source_id, payload, updated)
        update_visibility(db)
    return {
        "id": source_id,
        **payload.model_dump(),
        "config": _masked_config(payload.config),
        "updated_at": updated,
    }


@app.delete("/api/rules/{rule_id:path}", status_code=204)
def delete_rule(rule_id: str) -> None:
    with connect() as db:
        cursor = db.execute("DELETE FROM search_rules WHERE id = ?", (rule_id,))
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="Regel nicht gefunden")
        refresh_jobs(db)


@app.delete("/api/sources/{source_id:path}", status_code=204)
def delete_source(source_id: str) -> None:
    with connect() as db:
        cursor = db.execute("DELETE FROM job_sources WHERE id = ?", (source_id,))
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="Quelle nicht gefunden")
        update_visibility(db)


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


def _search_adzuna(source: Any, profile: dict[str, Any], known_ids: set[str]) -> list[dict]:
    settings = _source_settings(source, profile)
    config = settings["config"]
    return search_adzuna(
        terms=settings["queries"],
        app_id=_option(config, "app_id"),
        app_key=_option(config, "app_key"),
        location=settings["location"],
        radius_km=settings["radius_km"],
        days=int(config.get("days", 7)),
        limit=int(config.get("limit", 150)),
    )


def _search_personio(source: Any, profile: dict[str, Any], known_ids: set[str]) -> list[dict]:
    settings = _source_settings(source, profile)
    return search_personio(
        terms=settings["queries"],
        companies=_companies(settings["config"]),
        limit=int(settings["config"].get("limit", 150)),
    )


# Quellen mit funktionierendem Adapter. Andere aktivierte Quellen gelten als übersprungen.
SOURCE_ADAPTERS: dict[str, Any] = {
    "karriere-nrw": _search_karriere_nrw,
    "arbeitsagentur": _search_arbeitsagentur,
    "personio": _search_personio,
    "adzuna": _search_adzuna,
}

# Diese Quellen zeigen oft Anzeigen, die es auch bei den anderen gibt. Dort zählt deshalb zusätzlich
# zur Adresse, ob Titel, Arbeitgeber und Ort übereinstimmen. Adzuna sammelt fremde Anzeigen und
# kommt als letzte an die Reihe, damit das Original mit voller Beschreibung gewinnt.
OVERLAPPING_PREFIXES = ("adzuna:", "personio:")
SEARCHED_LAST = ("adzuna",)


def _known_posting(db: Any, vacancy: dict[str, Any]) -> Any:
    """Dieselbe Stelle aus einer anderen Quelle, falls eine der beiden Quellen sich überschneidet."""
    key = posting_key(vacancy.get("title"), vacancy.get("company"))
    if key is None:
        return None
    prefix = vacancy["id"].split(":", 1)[0] + ":"
    for row in db.execute("SELECT id, title, company, location FROM jobs"):
        if row["id"].startswith(prefix):
            continue
        if not vacancy["id"].startswith(OVERLAPPING_PREFIXES) and not row["id"].startswith(OVERLAPPING_PREFIXES):
            continue
        if posting_key(row["title"], row["company"]) == key and same_place(row["location"], vacancy.get("location")):
            return row
    return None


def _ids_with_details(db: Any) -> set[str]:
    """Stellen, deren Einzelheiten schon da sind. Scheiterte der Abruf, wird er beim nächsten Lauf nachgeholt."""
    return {
        row["id"] for row in db.execute(
            """SELECT id FROM jobs WHERE COALESCE(description, '') != '' OR imported_score IS NOT NULL
            OR (json_valid(raw_json) AND json_type(raw_json, '$.details') IS NOT NULL)"""
        )
    }


def _hide_offline_jobs(run_started: str) -> None:
    """Blendet abgelaufene Anzeigen aus. Wirft nie: Der Suchlauf ist da schon gespeichert und bleibt, wie er ist."""
    try:
        result = check_offline(connect, run_started)
        with connect() as db:
            update_visibility(db)
    except Exception as err:
        _LOGGER.error("Prüfung auf abgelaufene Anzeigen fehlgeschlagen: %s", err)
        return
    if result["unconfirmed"]:
        _LOGGER.warning(
            "Abgelaufene Anzeigen nicht erkannt: %s Abrufe ohne Treffer, aber keiner mit Daten", result["unconfirmed"]
        )
    if result["stopped"]:
        _LOGGER.warning("Prüfung auf abgelaufene Anzeigen abgebrochen: %s", result["stopped"])
    _LOGGER.info("Anzeigen geprüft: %s online, %s offline", result["online"], result["offline"])


def _is_new_posting(db: Any, job_id: str, started: str) -> bool:
    row = db.execute(
        """SELECT hidden, (SELECT MIN(d.first_seen_at) FROM jobs d WHERE d.duplicate_of = jobs.id) AS earliest
        FROM jobs WHERE id = ?""",
        (job_id,),
    ).fetchone()
    return row["hidden"] is None and (row["earliest"] is None or row["earliest"] >= started)


# Quellen, die es nicht mehr gibt: ID -> Grund für das Protokoll
RETIRED_SOURCES = {
    "bund": "service.bund.de bietet seit dem Neustart der Seite im Dezember 2026 keinen RSS-Feed mehr an",
}


def retire_sources() -> list[str]:
    """Macht weggefallene Quellen beim Start zu ausgeschalteten Einträgen der Merkliste.

    Ohne das würde jeder Suchlauf sie als „nicht abgefragt“ melden und nur teilweise gelingen.
    Danach sind sie vom Typ „web“; wer sie als Merkliste wieder einschaltet, behält das.
    """
    retired = []
    with connect() as db:
        for source_id, reason in RETIRED_SOURCES.items():
            cursor = db.execute(
                """UPDATE job_sources SET enabled = 0, source_type = 'web', updated_at = ?
                WHERE id = ? AND source_type = 'api'""",
                (now_iso(), source_id),
            )
            if cursor.rowcount:
                retired.append(source_id)
                _LOGGER.warning("Quelle „%s“ ausgeschaltet: %s", source_id, reason)
    return retired


def close_interrupted_runs() -> None:
    """Schließt Suchläufe ab, die ein Neustart unterbrochen hat; sonst stünden sie für immer auf „läuft“."""
    with connect() as db:
        cursor = db.execute(
            "UPDATE runs SET status = 'failed', finished_at = ?, error_summary = ? WHERE status = 'running'",
            (now_iso(), "Durch einen Neustart abgebrochen"),
        )
        if cursor.rowcount:
            _LOGGER.warning("%s unterbrochene Suchläufe als fehlgeschlagen vermerkt", cursor.rowcount)


def refresh_stored_jobs() -> None:
    """Bewertet beim Start gespeicherte Stellen neu, damit eine geänderte Bewertung sofort gilt. Wirft nie."""
    try:
        with connect() as db:
            counts = refresh_jobs(db)
    except Exception as err:  # die Stellen behalten dann ihre bisherigen Punkte
        _LOGGER.error("Neubewertung beim Start fehlgeschlagen: %s", err)
        return
    _LOGGER.info(
        "Stellen neu bewertet; ausgeblendet: %s unter den Mindestpunkten, %s Dubletten, %s offline",
        counts["punkte"], counts["dublette"], counts["offline"],
    )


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
        known_ids = _ids_with_details(db)

    started = now_iso()
    with connect() as db:
        cursor = db.execute(
            "INSERT INTO runs (started_at, status, note) VALUES (?, 'running', ?)",
            (started, "Täglicher Suchlauf" if trigger == "schedule" else None),
        )
        run_id = cursor.lastrowid

    found_total = 0
    new_ids: list[str] = []
    errors: list[str] = []
    supported_sources = [
        source for source in sources
        if source["id"] in SOURCE_ADAPTERS and source["source_type"] == "api"
    ]
    supported_sources.sort(key=lambda source: source["id"] in SEARCHED_LAST)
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
            errors.extend(f"{source['name']}: {warning}" for warning in getattr(vacancies, "warnings", []))
            now = now_iso()
            with connect() as db:
                for vacancy in vacancies:
                    # Wieder in den Treffern, also online, auch wenn die Adresse an einem anderen Eintrag hängt.
                    db.execute(
                        "UPDATE jobs SET offline_at=NULL WHERE offline_at IS NOT NULL AND (id=? OR url=?)",
                        (vacancy["id"], vacancy.get("url")),
                    )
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
                    if exists is None and duplicate is None:
                        duplicate = _known_posting(db, vacancy)
                    if duplicate is not None or (exists is not None and exists["imported_score"] is not None):
                        found_total += 1
                        db.execute(
                            """UPDATE jobs SET last_seen_at=?,offline_at=NULL,
                            application_deadline=COALESCE(?,application_deadline) WHERE id=?""",
                            (now, vacancy.get("application_deadline"), (duplicate or exists)["id"]),
                        )
                        continue
                    if exists is None:
                        if score < min_score:
                            continue
                        found_total += 1
                        new_ids.append(vacancy["id"])
                        known_ids.add(vacancy["id"])
                        db.execute(
                            """INSERT INTO jobs
                            (id,title,company,location,url,source,description,salary_min,salary_max,
                             remote_type,score,base_score,status,notes,
                             published_at,application_deadline,first_seen_at,last_seen_at,created_at,updated_at,raw_json)
                            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,'neu','',?,?,?,?,?,?,?)""",
                            (
                                vacancy["id"], vacancy["title"], vacancy.get("company"),
                                vacancy.get("location"), vacancy.get("url"), vacancy.get("source"),
                                vacancy.get("description"), vacancy.get("salary_min"),
                                vacancy.get("salary_max"), vacancy.get("remote_type"),
                                score, score, vacancy.get("published_at"), vacancy.get("application_deadline"),
                                now, now, now, now, json.dumps(vacancy.get("raw", {}), ensure_ascii=False),
                            ),
                        )
                    else:
                        found_total += 1
                        # Ein Treffer ohne Details (schon bekannt, daher nicht erneut abgefragt)
                        # darf die gespeicherte Beschreibung nicht löschen, die Punkte nicht senken.
                        # Auch Einzelheiten ohne Beschreibung zählen, sonst würden sie täglich neu abgefragt.
                        if vacancy.get("description") or "details" in (vacancy.get("raw") or {}):
                            db.execute(
                                """UPDATE jobs SET title=?,company=?,location=?,url=?,source=?,description=?,
                                salary_min=COALESCE(?,salary_min),salary_max=COALESCE(?,salary_max),
                                remote_type=COALESCE(?,remote_type),
                                base_score=?,score=CASE WHEN status IN ('gemerkt','verworfen') THEN score ELSE ? END,
                                published_at=?,application_deadline=COALESCE(?,application_deadline),
                                last_seen_at=?,updated_at=?,raw_json=? WHERE id=?""",
                                (
                                    vacancy["title"], vacancy.get("company"), vacancy.get("location"),
                                    vacancy.get("url"), vacancy.get("source"), vacancy.get("description") or "",
                                    vacancy.get("salary_min"), vacancy.get("salary_max"), vacancy.get("remote_type"),
                                    score, score, vacancy.get("published_at"),
                                    vacancy.get("application_deadline"), now, now,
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
        refresh_jobs(db)
        # Neu ist nur, was in der Liste steht und nicht bloß eine schon bekannte Stelle erneut ausschreibt.
        new_ids = [job_id for job_id in new_ids if _is_new_posting(db, job_id, started)]
    new_total = len(new_ids)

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
    if any(source["id"] == "arbeitsagentur" for source in supported_sources):
        _hide_offline_jobs(started)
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
