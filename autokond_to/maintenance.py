"""Согласованная копия SQLite и неизменяемых оригиналов; запускать ежедневно."""
import argparse
import sqlite3
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from .db import DATA
from .legacy import database_path


def backup(destination):
    destination = Path(destination).resolve()
    if destination == DATA or DATA in destination.parents:
        raise ValueError('Копии следует хранить вне рабочего каталога данных')
    destination.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = destination / ('autokond-' + datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S-%f') + '.tar.gz')
    with tempfile.TemporaryDirectory() as temp:
        copy = Path(temp)/'database.sqlite'
        legacy_path = database_path()
        legacy_copy = Path(temp)/'legacy-database.sqlite'
        # Резервируем запись в обе базы, чтобы реквизиты и дополнения попали
        # в одну согласованную копию. Сами снимки читаются отдельными соединениями.
        with sqlite3.connect(DATA/'database.sqlite', uri=True, timeout=15) as lock:
            if legacy_path.exists():
                lock.execute('ATTACH DATABASE ? AS registry', (legacy_path.resolve().as_uri()+'?mode=rw',))
            lock.execute('BEGIN IMMEDIATE')
            with sqlite3.connect(DATA/'database.sqlite') as source, sqlite3.connect(copy) as output:
                source.backup(output)
            if legacy_path.exists():
                with sqlite3.connect(legacy_path.resolve().as_uri()+'?mode=ro', uri=True) as source, sqlite3.connect(legacy_copy) as output:
                    source.backup(output)
        with tarfile.open(target, 'w:gz') as archive:
            archive.add(copy, arcname='database.sqlite')
            if legacy_copy.exists():
                archive.add(legacy_copy, arcname='legacy-database.sqlite')
            with sqlite3.connect(copy) as connection:
                for (path,) in connection.execute('SELECT path FROM documents UNION SELECT path FROM document_images'):
                    archive.add(DATA/path, arcname=path)
    target.chmod(0o600)
    return target


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('backup_directory')
    args = parser.parse_args()
    print(backup(args.backup_directory))
