import re
import shutil
import subprocess
import time
from datetime import datetime, timezone

from PIL import Image, ImageOps
from .db import DATA, db

FIELDS = ('vin', 'reg_number', 'brand', 'model', 'category', 'owner', 'year', 'body_number', 'chassis_number')


def extract(text):
    """Консервативный разбор: отсутствующие значения остаются пустыми."""
    output = dict.fromkeys(FIELDS, '')
    upper = text.upper()
    vin = re.search(r'(?<![A-Z0-9])[A-HJ-NPR-Z0-9]{17}(?![A-Z0-9])', upper)
    if vin:
        output['vin'] = vin.group()
    plate = re.search(r'[АВЕКМНОРСТУХABEKMHOPCTYX]\s*\d{3}\s*[АВЕКМНОРСТУХABEKMHOPCTYX]{2}\s*\d{2,3}', upper)
    if plate:
        output['reg_number'] = re.sub(r'\s', '', plate.group()).translate(str.maketrans('ABEKMHOPCTYX', 'АВЕКМНОРСТУХ'))
    category = re.search(r'\b([ABCDАВСД])\s*/\s*[MМ]([123])\b', upper)
    if category:
        output['category'] = category[1].translate(str.maketrans('АВСД', 'ABCD')) + '/M' + category[2]
    for line in text.splitlines():
        match = re.search(r'(?:марка[, ]*модель|марка|модель)\s*[:\-]?\s+(.+)', line, re.I)
        if match:
            value = match[1].strip()
            parts = value.split(maxsplit=1)
            output['brand'] = parts[0]
            output['model'] = parts[1] if len(parts) > 1 else value
        match = re.search(r'год\s+выпуска\D*((?:19|20)\d{2})', line, re.I)
        if match:
            output['year'] = match[1]
        match = re.search(r'(ООО|МКУ|АО|ИП)\s+[«"].+?[»"]', line)
        if match:
            output['owner'] = match.group()
    return output


def utcnow():
    return datetime.now(timezone.utc).isoformat()


def run_one():
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        job = c.execute("SELECT j.*,d.path FROM recognition_jobs j JOIN documents d ON d.id=j.document_id WHERE j.status='queued' AND j.available_at<=? ORDER BY j.id LIMIT 1", (time.time(),)).fetchone()
        if not job:
            return False
        c.execute("UPDATE recognition_jobs SET status='processing',attempts=attempts+1,started_at=? WHERE id=?", (utcnow(), job['id']))
    start = time.monotonic()
    working = DATA / ('working-' + str(job['id']) + '.png')
    try:
        if not shutil.which('tesseract'):
            raise RuntimeError('Tesseract не установлен. Установите движок и языки rus/eng; доступен ручной ввод.')
        with Image.open(DATA / job['path']) as image:
            image = ImageOps.exif_transpose(image).convert('RGB')
            image.thumbnail((2600, 2600))
            ImageOps.autocontrast(ImageOps.grayscale(image)).save(working)
        response = subprocess.run(['tesseract', str(working), 'stdout', '-l', 'rus+eng', '--psm', '6'], capture_output=True, text=True, timeout=120)
        if response.returncode:
            raise RuntimeError(response.stderr[-1000:])
        if not response.stdout.strip():
            raise RuntimeError('Текст не обнаружен; проверьте качество фото или введите данные вручную')
        fields = extract(response.stdout)
        with db() as c:
            for name, value in fields.items():
                c.execute('INSERT INTO recognized_fields(job_id,name,original_value) VALUES(?,?,?)', (job['id'], name, value))
            c.execute("UPDATE recognition_jobs SET status='completed',raw_text=?,completed_at=?,duration_ms=?,error=NULL WHERE id=?", (response.stdout, utcnow(), (time.monotonic()-start)*1000, job['id']))
    except Exception as error:
        attempts = job['attempts'] + 1
        # Ошибки окружения не исправляются повторным запуском.
        retry = attempts < 3 and isinstance(error, (TimeoutError, subprocess.TimeoutExpired))
        with db() as c:
            c.execute('UPDATE recognition_jobs SET status=?,error=?,completed_at=?,available_at=? WHERE id=?', ('queued' if retry else 'failed', str(error)[:1500], utcnow(), time.time()+30, job['id']))
    finally:
        working.unlink(missing_ok=True)
    return True


def main():
    from .db import initialize
    initialize()
    # Один worker на хранилище; файловая блокировка исключает параллельный запуск.
    import fcntl
    with (DATA / 'worker.lock').open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with db() as c:
            c.execute("UPDATE recognition_jobs SET status='queued',error='Восстановлено после перезапуска' WHERE status='processing'")
        while True:
            if not run_one():
                time.sleep(2)


if __name__ == '__main__':
    main()
