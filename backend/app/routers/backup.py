import os
import gzip
import re
import subprocess
from tempfile import NamedTemporaryFile
from datetime import datetime, timedelta
from pathlib import Path
from typing import List
from zoneinfo import ZoneInfo
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session
from app.database import SessionLocal, get_db
from app import models, schemas
from app.auth import get_current_user
from app.config import settings

router = APIRouter(prefix="/api/backup", tags=["backup"])

BACKUP_DIR = Path("/backups")
BACKUP_TABLES = (
    "medications",
    "stock_entries",
    "therapies",
    "therapy_suspensions",
    "therapy_schedule_history",
    "therapy_stock_usage",
)
OWNER_TABLE = "medtracker_backup_owners"
BACKUP_HEADER = "-- MedTracker backup v3"
COPY_HEADER = re.compile(r"COPY public\.([a-z_]+) \(([a-z_, ]+)\) FROM stdin;")
APP_TIMEZONE = ZoneInfo(settings.tz)


def _ensure_backup_dir():
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)


def _is_supported_backup_name(filename: str) -> bool:
    return filename.startswith("medtracker_") and (
        filename.endswith(".sql.gz") or filename.endswith(".sql")
    )


def _parse_backup_timestamp(path: Path) -> datetime:
    stat = path.stat()
    stem = path.name
    if stem.endswith(".sql.gz"):
        stem = stem[:-7]
    elif stem.endswith(".sql"):
        stem = stem[:-4]
    if stem.startswith("medtracker_imported_"):
        stem = stem.replace("medtracker_imported_", "", 1)
    elif stem.startswith("medtracker_"):
        stem = stem.replace("medtracker_", "", 1)
    try:
        return datetime.strptime(stem, "%Y%m%d_%H%M%S").replace(tzinfo=APP_TIMEZONE)
    except ValueError:
        return datetime.fromtimestamp(stat.st_mtime, tz=APP_TIMEZONE)


def _backup_columns(table: str) -> tuple[str, ...]:
    if table == OWNER_TABLE:
        return ("id", "username")
    return tuple(column.name for column in models.Base.metadata.tables[table].columns)


def _read_copy_sections(raw: str) -> dict[str, tuple[tuple[str, ...], list[str]]]:
    sections = {}
    lines = iter(raw.replace("\r\n", "\n").split("\n"))
    for line in lines:
        match = COPY_HEADER.fullmatch(line)
        if match is None:
            continue
        table, field_list = match.groups()
        columns = tuple(field.strip() for field in field_list.split(","))
        rows = []
        for row in lines:
            if row == r"\.":
                break
            rows.append(row)
        else:
            raise ValueError(f"Sezione incompleta nel backup: {table}")

        if table not in (*BACKUP_TABLES, OWNER_TABLE):
            continue
        if (
            table in sections or len(set(columns)) != len(columns)
            or not set(columns) <= set(_backup_columns(table))
        ):
            raise ValueError(f"Colonne non valide nel backup: {table}")
        sections[table] = (columns, rows)

    return sections


def _build_restore_sql(raw: str) -> bytes:
    sections = _read_copy_sections(raw)
    if not {"medications", "stock_entries"} <= sections.keys():
        raise ValueError("Il backup deve contenere farmaci e movimenti di scorta")
    if raw.startswith(BACKUP_HEADER) and "therapy_stock_usage" not in sections:
        raise ValueError("Il backup dei consumi automatici è incompleto")

    def copy(table: str, target: str) -> str:
        columns, rows = sections[table]
        return "\n".join([f"COPY {target} ({', '.join(columns)}) FROM stdin;", *rows, r"\."])

    tables = ", ".join(f"public.{table}" for table in BACKUP_TABLES)
    statements = [f"LOCK TABLE {tables} IN ACCESS EXCLUSIVE MODE;"]
    if "therapies" in sections or raw.startswith("-- MedTracker backup "):
        if not {"therapies", "therapy_suspensions", "therapy_schedule_history", OWNER_TABLE} <= sections.keys():
            raise ValueError("Il backup delle terapie è incompleto")
        statements.extend([
            f"TRUNCATE TABLE {tables} RESTART IDENTITY;",
            copy("medications", "public.medications"),
            copy("stock_entries", "public.stock_entries"),
            "CREATE TEMP TABLE restore_owners (id integer PRIMARY KEY, username text NOT NULL UNIQUE) ON COMMIT DROP;",
            copy(OWNER_TABLE, "restore_owners"),
            "CREATE TEMP TABLE restore_therapies (LIKE public.therapies INCLUDING DEFAULTS) ON COMMIT DROP;",
            copy("therapies", "restore_therapies"),
            """
DO $$
BEGIN
    IF EXISTS (
        SELECT FROM restore_therapies AS therapy
        WHERE therapy.user_id IS NOT NULL AND NOT EXISTS (
            SELECT FROM restore_owners AS owner
            JOIN public.users AS account USING (username)
            WHERE owner.id = therapy.user_id
        )
    ) THEN
        RAISE EXCEPTION 'Uno o più utenti associati alle terapie sono assenti';
    END IF;
END $$;
UPDATE restore_therapies AS therapy
SET user_id = account.id
FROM restore_owners AS owner JOIN public.users AS account USING (username)
WHERE therapy.user_id = owner.id;
INSERT INTO public.therapies SELECT * FROM restore_therapies;
""",
            copy("therapy_suspensions", "public.therapy_suspensions"),
            copy("therapy_schedule_history", "public.therapy_schedule_history"),
        ])
    else:
        if {"therapy_suspensions", "therapy_schedule_history", "therapy_stock_usage", OWNER_TABLE} & sections.keys():
            raise ValueError("Il backup delle terapie è incompleto")
        medication_columns = sections["medications"][0]
        columns = ", ".join(medication_columns)
        updates = ", ".join(f"{column} = EXCLUDED.{column}" for column in medication_columns if column != "id")
        dosage_mismatch = (
            "OR archived.dosage IS DISTINCT FROM current_medication.dosage"
            if "dosage" in medication_columns else ""
        )
        statements.extend([
            "CREATE TEMP TABLE restore_medications (LIKE public.medications INCLUDING DEFAULTS) ON COMMIT DROP;",
            copy("medications", "restore_medications"),
            f"""
DO $$
BEGIN
    IF EXISTS (
        SELECT FROM public.therapies AS therapy
        JOIN public.medications AS current_medication ON current_medication.id = therapy.medication_id
        LEFT JOIN restore_medications AS archived ON archived.id = current_medication.id
        WHERE archived.id IS NULL
            OR (archived.name, archived.unit)
                IS DISTINCT FROM (current_medication.name, current_medication.unit)
            {dosage_mismatch}
    ) THEN
        RAISE EXCEPTION 'Il backup delle scorte non è compatibile con i farmaci delle terapie presenti';
    END IF;
END $$;
TRUNCATE TABLE public.stock_entries, public.therapy_stock_usage RESTART IDENTITY;
DELETE FROM public.medications AS medication
WHERE NOT EXISTS (SELECT FROM restore_medications WHERE id = medication.id);
""",
            f"INSERT INTO public.medications ({columns}) SELECT {columns} FROM restore_medications "
            f"ON CONFLICT (id) DO UPDATE SET {updates};",
            copy("stock_entries", "public.stock_entries"),
        ])

    if "therapy_stock_usage" in sections:
        statements.append(copy("therapy_stock_usage", "public.therapy_stock_usage"))
    else:
        statements.append("""
INSERT INTO public.therapy_stock_usage (medication_id, usage_date)
SELECT DISTINCT medication_id, created_at::date - 1
FROM public.stock_entries
WHERE created_at::time = TIME '00:00:00'
  AND notes = 'uso per terapia del ' || to_char(created_at::date - 1, 'YYYYMMDD');
""")

    # Unlike setval(), ALTER SEQUENCE ... RESTART rolls back with the data.
    for table in BACKUP_TABLES:
        if table in sections and "id" in _backup_columns(table):
            statements.append(f"""
DO $$
BEGIN
    EXECUTE format('ALTER SEQUENCE %s RESTART WITH %s',
        pg_get_serial_sequence('public.{table}', 'id'),
        (SELECT coalesce(max(id)::bigint, 0) + 1 FROM public.{table}));
END $$;
""")
    return "\n".join([*statements, ""]).encode("utf-8")


def _read_backup_sql(filepath: Path) -> bytes:
    if filepath.name.endswith(".sql.gz"):
        with gzip.open(filepath, "rb") as gz_file:
            return gz_file.read()
    return filepath.read_bytes()


def _get_backup_files() -> List[schemas.BackupFile]:
    _ensure_backup_dir()
    files = []
    backup_paths = sorted(
        [path for path in BACKUP_DIR.iterdir() if path.is_file() and _is_supported_backup_name(path.name)],
        reverse=True,
    )
    for f in backup_paths:
        stat = f.stat()
        files.append(schemas.BackupFile(
            filename=f.name,
            size_bytes=stat.st_size,
            created_at=_parse_backup_timestamp(f),
        ))
    return files


def _run_backup_sql(sql: bytes) -> subprocess.CompletedProcess:
    cmd = [
        "psql",
        "-X",
        "--quiet",
        "--no-align",
        "--tuples-only",
        "--set=ON_ERROR_STOP=1",
        "--single-transaction",
        "--file=-",
        f"--host={settings.postgres_host}",
        f"--username={settings.postgres_user}",
        f"--dbname={settings.postgres_db}",
    ]
    env = os.environ.copy()
    env["PGPASSWORD"] = settings.postgres_password
    env["PGCLIENTENCODING"] = "UTF8"
    return subprocess.run(cmd, input=sql, capture_output=True, env=env)


def create_backup() -> str:
    _ensure_backup_dir()
    timestamp = datetime.now(APP_TIMEZONE).strftime("%Y%m%d_%H%M%S")
    filename = f"medtracker_{timestamp}.sql.gz"
    filepath = BACKUP_DIR / filename

    statements = [
        "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;",
        f"SELECT '{BACKUP_HEADER}';",
    ]
    for table in (*BACKUP_TABLES, OWNER_TABLE):
        columns = ", ".join(_backup_columns(table))
        source = f"SELECT {columns} FROM public.{table}"
        if table == OWNER_TABLE:
            source = (
                "SELECT id, username FROM public.users "
                "WHERE id IN (SELECT user_id FROM public.therapies)"
            )
        statements.extend([
            f"SELECT 'COPY public.{table} ({columns}) FROM stdin;';",
            f"COPY ({source}) TO STDOUT;",
            "SELECT chr(92) || '.';",
        ])
    result = _run_backup_sql("\n".join(statements).encode("utf-8"))
    if result.returncode != 0:
        raise RuntimeError(f"Backup failed: {result.stderr.decode()}")

    with NamedTemporaryFile(dir=BACKUP_DIR, delete=False) as temporary:
        temporary_path = Path(temporary.name)
    try:
        with gzip.open(temporary_path, "wb") as gz_file:
            gz_file.write(result.stdout)
        temporary_path.replace(filepath)
    finally:
        temporary_path.unlink(missing_ok=True)

    return filename


def get_backup_retention_days() -> int:
    db = SessionLocal()
    try:
        configured = (
            db.query(models.Setting)
            .filter(models.Setting.key == "backup_retention_days")
            .first()
        )
        if configured and configured.value is not None:
            try:
                value = int(configured.value)
                if 0 <= value <= 3650:
                    return value
            except ValueError:
                pass
        return max(0, min(settings.backup_retention_days, 3650))
    finally:
        db.close()


def prune_expired_backups(
    retention_days: int,
    now: datetime | None = None,
) -> List[str]:
    """Delete expired backup files while always preserving the newest one."""
    if retention_days <= 0:
        return []

    _ensure_backup_dir()
    paths = [
        path
        for path in BACKUP_DIR.iterdir()
        if path.is_file() and _is_supported_backup_name(path.name)
    ]
    if not paths:
        return []

    reference_time = now or datetime.now(APP_TIMEZONE)
    if reference_time.tzinfo is None:
        reference_time = reference_time.replace(tzinfo=APP_TIMEZONE)
    cutoff = reference_time - timedelta(days=retention_days)
    newest = max(paths, key=_parse_backup_timestamp)

    deleted = []
    for path in paths:
        if path != newest and _parse_backup_timestamp(path) < cutoff:
            path.unlink()
            deleted.append(path.name)
    return sorted(deleted)


@router.get("", response_model=List[schemas.BackupFile])
def list_backups(_: models.User = Depends(get_current_user)):
    return _get_backup_files()


@router.post("/create", response_model=schemas.BackupFile, status_code=201)
def trigger_backup(_: models.User = Depends(get_current_user)):
    try:
        filename = create_backup()
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))
    files = _get_backup_files()
    for f in files:
        if f.filename == filename:
            return f
    raise HTTPException(status_code=500, detail="Backup created but not found")


@router.post("/upload", response_model=schemas.BackupFile, status_code=201)
async def upload_backup(
    file: UploadFile = File(...),
    _: models.User = Depends(get_current_user),
):
    if not file.filename or not (
        file.filename.endswith(".sql.gz") or file.filename.endswith(".sql")
    ):
        raise HTTPException(status_code=400, detail="Il file deve essere un .sql o .sql.gz")
    _ensure_backup_dir()
    # Use the original filename if it matches the convention, otherwise timestamp it
    safe_name = Path(file.filename).name
    suffix = ".sql.gz" if safe_name.endswith(".sql.gz") else ".sql"
    if not safe_name.startswith("medtracker_"):
        timestamp = datetime.now(APP_TIMEZONE).strftime("%Y%m%d_%H%M%S")
        safe_name = f"medtracker_imported_{timestamp}{suffix}"
    filepath = BACKUP_DIR / safe_name
    content = await file.read()
    if safe_name.endswith(".sql.gz") and content[:2] != b"\x1f\x8b":
        raise HTTPException(status_code=400, detail="Il file non è un archivio gzip valido")
    filepath.write_bytes(content)
    stat = filepath.stat()
    return schemas.BackupFile(
        filename=safe_name,
        size_bytes=stat.st_size,
        created_at=_parse_backup_timestamp(filepath),
    )


@router.get("/download/{filename}")
def download_backup(
    filename: str,
    _: models.User = Depends(get_current_user),
):
    filepath = BACKUP_DIR / filename
    if not filepath.exists() or not _is_supported_backup_name(filename):
        raise HTTPException(status_code=404, detail="Backup not found")
    return FileResponse(
        path=str(filepath),
        filename=filename,
        media_type="application/gzip" if filename.endswith(".gz") else "application/sql",
    )


@router.post("/restore/{filename}", status_code=200)
def restore_backup(
    filename: str,
    _: models.User = Depends(get_current_user),
):
    if not _is_supported_backup_name(filename):
        raise HTTPException(status_code=400, detail="Invalid backup filename")
    filepath = BACKUP_DIR / filename
    if not filepath.exists():
        raise HTTPException(status_code=404, detail="Backup file not found")

    try:
        sql = _build_restore_sql(_read_backup_sql(filepath).decode("utf-8"))
    except (ValueError, EOFError, gzip.BadGzipFile) as exc:
        raise HTTPException(status_code=400, detail=f"Backup non valido: {exc}") from exc

    result = _run_backup_sql(sql)
    if result.returncode != 0:
        raise HTTPException(
            status_code=500,
            detail=f"Restore failed: {result.stderr.decode()}"
        )

    return {"detail": f"Restored from {filename} successfully"}


@router.delete("/{filename}", status_code=204)
def delete_backup(
    filename: str,
    _: models.User = Depends(get_current_user),
):
    if not _is_supported_backup_name(filename):
        raise HTTPException(status_code=400, detail="Invalid backup filename")
    filepath = BACKUP_DIR / filename
    if not filepath.exists():
        raise HTTPException(status_code=404, detail="Backup not found")
    filepath.unlink()
