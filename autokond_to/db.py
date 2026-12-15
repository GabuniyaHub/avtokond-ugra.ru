import hashlib
import json
import os
import secrets
import sqlite3
from contextlib import contextmanager
from pathlib import Path

DATA = Path(os.environ.get('TO_DATA_DIR', './private/autokond-to')).resolve()


@contextmanager
def db():
    DATA.mkdir(parents=True, exist_ok=True, mode=0o700)
    connection = sqlite3.connect(DATA / 'database.sqlite', timeout=15, uri=True)
    connection.row_factory = sqlite3.Row
    connection.execute('PRAGMA foreign_keys=ON')
    connection.execute('PRAGMA journal_mode=WAL')
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def password_hash(password, salt=None):
    salt = salt or secrets.token_hex(16)
    return salt + ':' + hashlib.scrypt(password.encode(), salt=salt.encode(), n=16384, r=8, p=1).hex()


def audit(c, user, entity, entity_id, action, before=None, after=None):
    c.execute('INSERT INTO audit_log(user_id,entity,entity_id,action,before_json,after_json) VALUES(?,?,?,?,?,?)',
              (user, entity, entity_id, action, json.dumps(before, ensure_ascii=False), json.dumps(after, ensure_ascii=False)))


def initialize():
    with db() as c:
        c.executescript('''
        CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL,
          password_hash TEXT NOT NULL, roles TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1);
        CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY, user_id INTEGER REFERENCES users(id), expires REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS vehicles(id INTEGER PRIMARY KEY, vin TEXT, reg_number TEXT NOT NULL UNIQUE,
          brand TEXT NOT NULL, model TEXT NOT NULL, category TEXT NOT NULL, owner TEXT NOT NULL,
          year INTEGER, body_number TEXT, chassis_number TEXT);
        CREATE TABLE IF NOT EXISTS legacy_vehicle_details(legacy_id INTEGER PRIMARY KEY, values_json TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS documents(id INTEGER PRIMARY KEY, vehicle_id INTEGER REFERENCES vehicles(id),
          uploaded_by INTEGER NOT NULL REFERENCES users(id), sha256 TEXT NOT NULL, path TEXT NOT NULL,
          media_type TEXT NOT NULL, type TEXT, number TEXT, date TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP,
          UNIQUE(uploaded_by,sha256));
        CREATE TABLE IF NOT EXISTS document_images(id INTEGER PRIMARY KEY, document_id INTEGER NOT NULL REFERENCES documents(id),
          position INTEGER NOT NULL CHECK(position IN (1,2)), sha256 TEXT NOT NULL, path TEXT NOT NULL,
          media_type TEXT NOT NULL, detected_role TEXT, UNIQUE(document_id,position), UNIQUE(document_id,sha256));
        CREATE TABLE IF NOT EXISTS model_versions(id INTEGER PRIMARY KEY, version TEXT UNIQUE NOT NULL,
          weights_path TEXT, checksum TEXT, config TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS recognition_jobs(id INTEGER PRIMARY KEY, document_id INTEGER NOT NULL REFERENCES documents(id),
          model_id INTEGER NOT NULL REFERENCES model_versions(id), initiated_by INTEGER NOT NULL REFERENCES users(id),
          status TEXT NOT NULL CHECK(status IN ('queued','processing','completed','failed')), attempts INTEGER DEFAULT 0,
          error TEXT, raw_text TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP, started_at TEXT, completed_at TEXT,
          available_at REAL DEFAULT 0, duration_ms REAL);
        CREATE TABLE IF NOT EXISTS recognized_fields(id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES recognition_jobs(id),
          name TEXT NOT NULL, original_value TEXT, verified_value TEXT, confidence REAL, status TEXT DEFAULT 'draft',
          verified_by INTEGER REFERENCES users(id), verified_at TEXT);
        CREATE TABLE IF NOT EXISTS inspections(id INTEGER PRIMARY KEY, vehicle_id INTEGER NOT NULL REFERENCES vehicles(id),
          document_id INTEGER UNIQUE REFERENCES documents(id), mechanic_id INTEGER NOT NULL REFERENCES users(id),
          datetime TEXT NOT NULL, mileage INTEGER, result TEXT, remarks TEXT NOT NULL,
          conclusion TEXT, status TEXT NOT NULL DEFAULT 'scheduled', confirmed_at TEXT,
          request_key TEXT NOT NULL UNIQUE, request_hash TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS audit_log(id INTEGER PRIMARY KEY, user_id INTEGER REFERENCES users(id), entity TEXT NOT NULL,
          entity_id INTEGER NOT NULL, action TEXT NOT NULL, before_json TEXT, after_json TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS dictionaries(name TEXT PRIMARY KEY, values_json TEXT NOT NULL);
        ''')
        if not any(row['name'] == 'warnings' for row in c.execute('PRAGMA table_info(recognition_jobs)')):
            c.execute("ALTER TABLE recognition_jobs ADD COLUMN warnings TEXT NOT NULL DEFAULT '[]'")
        columns = c.execute('PRAGMA table_info(inspections)').fetchall()
        nullable = {'document_id','mileage','result','conclusion','confirmed_at'}
        if any(row['name'] in nullable and row['notnull'] for row in columns):
            c.commit()
            backup = DATA / 'before-optional-inspections.sqlite'
            if not backup.exists():
                with sqlite3.connect(backup) as target:c.backup(target)
                backup.chmod(0o600)
            schema = c.execute("SELECT sql FROM sqlite_master WHERE name='inspections'").fetchone()[0]
            schema = schema.replace('inspections','inspections_optional_migration',1)
            for old,new in (('document_id INTEGER NOT NULL UNIQUE','document_id INTEGER UNIQUE'),
                            ('mileage INTEGER NOT NULL','mileage INTEGER'),('result TEXT NOT NULL','result TEXT'),
                            ('conclusion TEXT NOT NULL','conclusion TEXT'),
                            ('confirmed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP','confirmed_at TEXT')):
                schema=schema.replace(old,new)
            c.execute('BEGIN IMMEDIATE')
            c.execute(schema)
            c.execute('INSERT INTO inspections_optional_migration SELECT * FROM inspections')
            c.execute('DROP TABLE inspections')
            c.execute('ALTER TABLE inspections_optional_migration RENAME TO inspections')
            c.commit()
        c.execute('INSERT OR IGNORE INTO model_versions(version,config) VALUES(?,?)',
                  ('tesseract-baseline-v1', json.dumps({'engine': 'tesseract', 'languages': 'rus+eng', 'psm': 6})))
        c.execute('INSERT OR IGNORE INTO model_versions(version,config) VALUES(?,?)',
                  ('local-sts-two-sides-v2', json.dumps({'engine':'tesseract','languages':'rus+eng','plate':'anchored-line-consensus','max_images':2})))
        c.execute('INSERT OR IGNORE INTO model_versions(version,config) VALUES(?,?)', ('local-sts-fields-v3',json.dumps({'engine':'tesseract','max_images':2,'vin':'anchored-line-consensus','owner':'anchored-block'})))
        c.execute('INSERT OR IGNORE INTO dictionaries VALUES(?,?)', ('categories', json.dumps(['B/M1', 'B/M2', 'D/M2', 'D/M3'])))
        username, password = os.environ.get('TO_ADMIN_USER'), os.environ.get('TO_ADMIN_PASSWORD')
        if username and password and not c.execute('SELECT 1 FROM users LIMIT 1').fetchone():
            if len(password) < 12:
                raise ValueError('TO_ADMIN_PASSWORD: минимум 12 символов')
            c.execute('INSERT INTO users(username,password_hash,roles) VALUES(?,?,?)', (username, password_hash(password), 'manager,mechanic'))
