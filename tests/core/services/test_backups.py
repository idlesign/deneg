from collections.abc import Callable
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from sqlite3 import connect

import pytest
from time_machine import TimeMachineFixture

from deneg.core.services.backups import BackupState, SQLiteBackups

def test_backup_copies_only_committed_wal_data_and_reuses_an_unchanged_snapshot(
    tmp_path: Path, run_backup_job: Callable[[], None],
) -> None:
    source = tmp_path / "ledger.sqlite3"
    directory = tmp_path / "backups"
    backups = SQLiteBackups(source, directory)

    with closing(connect(source)) as writer:
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("CREATE TABLE ledger (entry TEXT)")
        writer.execute("INSERT INTO ledger VALUES ('committed')")
        writer.commit()
        writer.execute("INSERT INTO ledger VALUES ('not committed')")

        pending = backups.request_backup()

        assert pending is not None and pending.state == BackupState.RUNNING
        assert backups.get_job() == backups.request_backup() == pending
        assert not backups.list_files()
        run_backup_job()

        first = backups.get_job()
        assert first is not None and first.state == BackupState.READY
        snapshot, = backups.list_files()
        assert snapshot.name == first.filename and snapshot.size > 0
        assert (directory / snapshot.name).stat().st_mode & 0o777 == 0o600

        with closing(connect(directory / snapshot.name)) as saved:
            assert saved.execute("SELECT entry FROM ledger").fetchall() == [("committed",)]

        writer.rollback()
        backups.request_backup()
        run_backup_job()

    second = backups.get_job()
    assert second is not None and second.identifier != first.identifier and second.state == BackupState.READY
    assert second.filename == first.filename and backups.list_files() == (snapshot,)

def test_backup_keeps_seven_newest_files_and_preserves_them_after_failure(
    tmp_path: Path, run_backup_job: Callable[[], None], time_machine: TimeMachineFixture,
) -> None:
    source = tmp_path / "ledger.sqlite3"
    directory = tmp_path / "backups"
    backups = SQLiteBackups(source, directory)
    created = []

    with closing(connect(source)) as writer:
        writer.execute("CREATE TABLE ledger (entry INTEGER)")

        for index in range(8):
            time_machine.move_to(datetime(2026, 12, 12, 8, 0, index, tzinfo=UTC), tick=False)
            writer.execute("INSERT INTO ledger VALUES (?)", (index,))
            writer.commit()
            backups.request_backup()
            run_backup_job()

            job = backups.get_job()
            assert job is not None and job.state == BackupState.READY
            created.append(job.filename)

    source.unlink()
    backups.request_backup()
    run_backup_job()

    failed = backups.get_job()
    assert failed is not None and failed.state == BackupState.FAILED
    assert [file.name for file in backups.list_files()] == created[:0:-1]
    assert sorted(path.name for path in directory.glob("deneg-*.sqlite3")) == created[1:]

    with pytest.raises(FileNotFoundError):
        backups.open_backup("../ledger.sqlite3")
