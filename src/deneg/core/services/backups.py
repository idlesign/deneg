import json
import logging
import re
import shutil
import sqlite3
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from filecmp import cmp
from pathlib import Path
from stat import S_ISREG
from tempfile import TemporaryDirectory
from threading import Thread
from typing import BinaryIO, Self
from uuid import uuid4

from django.conf import settings

logger = logging.getLogger(__name__)

_BACKUP_NAME = re.compile(r"deneg-\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}\.\d{6}Z\.sqlite3", re.ASCII)

class BackupState(StrEnum):
    RUNNING = "running"
    READY = "ready"
    FAILED = "failed"

@dataclass(frozen=True, slots=True)
class BackupJob:
    identifier: str
    state: BackupState
    filename: str = ""

@dataclass(frozen=True, slots=True)
class BackupFile:
    name: str
    size: int

class SQLiteBackups:
    """Keep a bounded set of checked snapshots of the ledger's SQLite file."""

    _limit = 7

    def __init__(self, source: Path, directory: Path) -> None:
        self._source = source
        self._directory = directory
        self._status_file = directory / ".job.json"

    @classmethod
    def for_default_database(cls) -> Self | None:
        """Enable backups only for the configured, file-based SQLite database."""
        config = settings.DATABASES["default"]
        name = config.get("NAME")
        storage = getattr(settings, "DENEG_STORAGE_DIR", None)

        if config["ENGINE"] != "django.db.backends.sqlite3" or not storage or not name:
            return None

        if name == ":memory:" or f"{name}".startswith("file:"):
            return None

        return cls(Path(name), Path(storage) / "backups")

    def list_files(self) -> tuple[BackupFile, ...]:
        """Return completed files newest first, excluding work files and links."""
        files = []

        for path in sorted(self._directory.glob("deneg-*.sqlite3"), reverse=True):
            if not _BACKUP_NAME.fullmatch(path.name):
                continue

            try:
                info = path.lstat()

            except FileNotFoundError:
                continue

            if S_ISREG(info.st_mode):
                files.append(BackupFile(path.name, info.st_size))

        return tuple(files)

    def open_backup(self, name: str) -> BinaryIO:
        """Open a named snapshot for streaming to an authorized caller."""
        path = self._directory / name

        if not _BACKUP_NAME.fullmatch(name) or not S_ISREG(path.lstat().st_mode):
            raise FileNotFoundError

        return path.open("rb")

    def _acquire_lock(self) -> sqlite3.Connection | None:
        # A separate database supplies a cross-process lock without locking the ledger.
        lock = sqlite3.connect(self._directory / ".lock.sqlite3", timeout=0, check_same_thread=False)

        try:
            lock.execute("BEGIN IMMEDIATE")

        except sqlite3.Error as error:
            lock.close()

            if error.sqlite_errorcode in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                return None

            raise

        return lock

    def _read_job(self) -> BackupJob | None:

        try:
            info = json.loads(self._status_file.read_text(encoding="utf-8"))
            return BackupJob(info["identifier"], BackupState(info["state"]), info["filename"])

        except (FileNotFoundError, ValueError, TypeError, KeyError):
            return None

    def _write_job(self, job: BackupJob) -> None:
        pending = self._status_file.with_suffix(".tmp")
        pending.write_text(json.dumps(asdict(job)), encoding="utf-8")
        pending.replace(self._status_file)

    def get_job(self) -> BackupJob | None:
        """Read the latest result or detect an interrupted background job."""
        job = self._read_job()

        if job is None or job.state != BackupState.RUNNING:
            return job

        lock = self._acquire_lock()

        if lock is None:
            return job

        with closing(lock):
            job = self._read_job()

            if job is not None and job.state == BackupState.RUNNING:
                return BackupJob(job.identifier, BackupState.FAILED)

        return job

    def request_backup(self) -> BackupJob | None:
        """Start at most one copy and return without waiting for it."""
        self._directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        lock = self._acquire_lock()

        if lock is None:
            current = self._read_job()
            return current if current is not None and current.state == BackupState.RUNNING else None

        job = BackupJob(uuid4().hex, BackupState.RUNNING)

        try:
            self._write_job(job)
            Thread(target=self._run, args=(job, lock), name="deneg-sqlite-backup", daemon=True).start()

        except (OSError, RuntimeError):
            lock.close()
            raise

        return job

    def _run(self, job: BackupJob, lock: sqlite3.Connection) -> None:

        with closing(lock):

            try:
                result = BackupJob(job.identifier, BackupState.READY, self._create_backup())

            except (OSError, sqlite3.Error) as error:
                logger.warning("Could not create SQLite backup (%s)", type(error).__name__)
                result = BackupJob(job.identifier, BackupState.FAILED)

            try:
                self._write_job(result)

            except OSError as error:
                logger.warning("Could not write SQLite backup status (%s)", type(error).__name__)

    def _create_backup(self) -> str:

        for pending in self._directory.glob(".pending-*"):
            if pending.is_dir() and not pending.is_symlink():
                shutil.rmtree(pending)

        with TemporaryDirectory(dir=self._directory, prefix=".pending-") as temporary:
            candidate = Path(temporary) / "snapshot.sqlite3"

            with (
                closing(sqlite3.connect(f"{self._source.resolve().as_uri()}?mode=ro", uri=True)) as source,
                closing(sqlite3.connect(candidate)) as destination,
            ):
                source.backup(destination, pages=256)

                if destination.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                    raise sqlite3.DatabaseError("SQLite backup failed quick_check")

            existing = self.list_files()

            if existing and cmp(candidate, self._directory / existing[0].name, shallow=False):
                return existing[0].name

            timestamp = datetime.now(UTC)
            name = f"deneg-{timestamp:%Y-%m-%d_%H-%M-%S.%fZ}.sqlite3"

            while (self._directory / name).exists():
                timestamp += timedelta(microseconds=1)
                name = f"deneg-{timestamp:%Y-%m-%d_%H-%M-%S.%fZ}.sqlite3"

            candidate.chmod(0o600)
            candidate.replace(self._directory / name)

            for old in existing[self._limit - 1:]:
                (self._directory / old.name).unlink(missing_ok=True)

        return name
