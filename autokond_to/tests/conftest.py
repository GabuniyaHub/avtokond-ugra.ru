import os
import sqlite3
import tempfile
from pathlib import Path
from datetime import datetime
import pytest


# Настроить хранилище до импорта любых модулей приложения при сборе тестов.
_suite_root=Path(tempfile.mkdtemp(prefix='autokond-suite-'))
os.environ['TO_DATA_DIR']=str(_suite_root/'data')
os.environ['TO_ADMIN_USER']='manager'
os.environ['TO_ADMIN_PASSWORD']='test-password-12345'
os.environ['TO_LEGACY_DB']=str(_suite_root/'legacy.sqlite')
with sqlite3.connect(_suite_root/'legacy.sqlite') as connection:
    connection.execute('CREATE TABLE buses(id INTEGER PRIMARY KEY,model TEXT,category TEXT,datetime TEXT,owner TEXT,reg_number TEXT)')


@pytest.fixture(autouse=True)
def fixed_business_clock(monkeypatch):
    # Проверки расписания не зависят от календарной даты запуска тестов.
    from autokond_to import scheduling
    monkeypatch.setattr(scheduling, 'now', lambda:datetime(2026,12,1,7,0,tzinfo=scheduling.ZONE))
