import re
import json
import shutil
import subprocess
import time
from datetime import datetime, timezone

from PIL import Image, ImageOps
from .db import DATA, db
from .document_images import image_rows
from .plate_ocr import recognize_plate
from .field_ocr import recognize_vin, recognize_owner

FIELDS = ('vin', 'reg_number', 'brand', 'model', 'category', 'owner', 'year', 'body_number', 'chassis_number')


def extract(text):
    """Extract only evidence present in OCR; missing fields remain empty."""
    output = dict.fromkeys(FIELDS, '')
    lines = [re.sub(r'\s+', ' ', line).strip() for line in text.splitlines() if line.strip()]
    upper = '\n'.join(lines).upper()
    upper = re.sub(r'(?<=[A-Z0-9]) (?=[A-Z0-9]{1,4}(?:\n|$))', '', upper)
    vin_text = upper.translate(str.maketrans('АВЕКМНОРСТУХ', 'ABEKMHOPCTYX'))
    vin = re.search(r'(?<![A-Z0-9])[A-HJ-NPR-Z0-9]{17}(?![A-Z0-9])', vin_text)
    if vin:
        output['vin'] = vin.group()
    # На копиях подпись часто склеивается со значением: «знакА123ВС186».
    upper = re.sub(r'(ЗНАК|НОМЕР)(?=[АВЕКМНОРСТУХABEKMHOPCTYX]\s*\d{3})', r'\1 ', upper)
    plate = re.search(
        r'(?<![А-ЯA-Z0-9])[АВЕКМНОРСТУХABEKMHOPCTYX]\s*\d{3}\s*'
        r'[АВЕКМНОРСТУХABEKMHOPCTYX0]{2}\s*\d{2,3}(?!\d)', upper,
    )
    if plate:
        value = re.sub(r'\s', '', plate.group())
        output['reg_number'] = (value[:4] + value[4:6].replace('0', 'O') + value[6:]).translate(
            str.maketrans('ABEKMHOPCTYX', 'АВЕКМНОРСТУХ'),
        )
    category = re.search(r'\b([ABCDАВСД])\s*/\s*[MМ]([123])\b', upper)
    if category:
        output['category'] = category[1].translate(str.maketrans('АВСД', 'ABCD')) + '/M' + category[2]
    else:
        category = re.search(r'КАТЕГОРИ[ЯИ].*?\b([ABCDАВСД])\s*$', upper, re.M)
        if category:
            output['category'] = category[1].translate(str.maketrans('АВСД', 'ABCD'))
    for index, line in enumerate(lines):
        match = re.search(r'(?:марка[, ]*модель|марка|Mapka|модель)\s*[:\-]?\s+(.+)', line, re.I)
        if match and not output['model']:
            value = match[1].strip()
            parts = value.split(maxsplit=1)
            output['brand'] = parts[0]
            output['model'] = parts[1] if len(parts) > 1 else value
        match = re.search(r'год\s+выпуска.*?\b((?:19|20)\d{2})\b', line, re.I)
        if match:
            output['year'] = match[1]
        for field, pattern in (
            ('body_number', r'^КУЗОВ|^КУЗОВА'),
            ('chassis_number', r'^ШАССИ'),
        ):
            if re.search(pattern, line, re.I):
                tail = ' '.join(lines[index:index + 2])
                if re.search(r'ОТСУТСТВУЕТ', tail, re.I):
                    output[field] = 'ОТСУТСТВУЕТ'
                else:
                    number = re.search(r'(?<![A-Z0-9])[A-ZА-Я0-9]{8,17}(?![A-Z0-9])', tail.upper())
                    if number and any(char.isdigit() for char in number.group()):
                        output[field] = number.group()
    output['owner'] = extract_owner(text)
    return output


def extract_owner(text):
    lines=[re.sub(r'\s+',' ',line).strip() for line in text.splitlines() if line.strip()]
    start=next((i for i,line in enumerate(lines) if re.search(r'СОБСТВЕННИК(?!\s*,)|ВЛАДЕЛЕЦ',line,re.I)),None)
    if start is None:
        match=re.search(r'(?:ООО|МКУ|АО|ИП)\s+[«"].+?[»"]',text)
        return match.group() if match else ''
    owner=[]
    tail=re.sub(r'^.*?(?:\)|СОБСТВЕННИК\s*[:：])','',lines[start],count=1,flags=re.I)
    candidates=([tail] if tail!=lines[start] and len(tail)>5 else [])+lines[start+1:start+13]
    for line in candidates:
        if re.search(r'РЕСПУБЛИК|КРАЙ|ОБЛАСТЬ|СУБЪЕКТ|^\W*РАЙОН\s|НАС[., ]|УЛИЦА|ОСОБЫЕ|ХАНТЫ|ОКРУГ',line,re.I):break
        if re.search(r'[a-zA-Z]{3,}',line):continue
        line=re.sub(r'[a-zA-Z]+','',line).strip(' |_*+.,;:—-^"“”')
        tokens=re.findall(r'[А-ЯЁа-яё-]+',line)
        if not tokens:continue
        # Не переносим в ФИО/наименование слитный OCR-мусор и смешанный регистр.
        if any(len(token)>25 and '-' not in token or (sum(c.isupper() for c in token)>len(token)*.7 and any(c.islower() for c in token)) for token in tokens):continue
        if not any(len(token)>=3 for token in tokens):continue
        owner.append(line)
    return ' '.join(owner).strip()


def recognize(image):
    """Bounded orientation search, then two text layouts for the best orientation."""
    image = ImageOps.exif_transpose(image).convert('RGB')
    image.thumbnail((2400,2400))
    binary = ImageOps.grayscale(image).point(lambda value:255 if value>100 else 0)
    image.thumbnail((2200, 2200))
    image = ImageOps.autocontrast(ImageOps.grayscale(image))
    if max(image.size) < 1800:
        scale = 1800 / max(image.size)
        image = image.resize((round(image.width * scale), round(image.height * scale)))
    best_text, best_score, best_angle = '', -1, 0
    import io
    import os
    env = {**os.environ, 'OMP_THREAD_LIMIT': '1'}

    def read(candidate, psm):
        stream = io.BytesIO()
        candidate.save(stream, format='PNG')
        result = subprocess.run(
            ['tesseract', 'stdin', 'stdout', '-l', 'rus+eng', '--psm', str(psm)],
            input=stream.getvalue(), capture_output=True, timeout=30, env=env,
        )
        if result.returncode:
            raise RuntimeError(result.stderr.decode(errors='replace')[-1000:])
        return result.stdout.decode(errors='replace')

    for angle in (0, 90, 180, 270):
        value = read(image.rotate(angle, expand=True), 6)
        fields = extract(value)
        score = sum(bool(v) for v in fields.values()) * 20
        score += len(re.findall(r'МАРКА|МОДЕЛЬ|СОБСТВЕННИК|РЕГИСТРАЦ|КАТЕГОРИЯ|ГОД ВЫПУСКА', value.upper())) * 5
        score += min(len(re.findall(r'[А-Яа-я]{3,}', value)), 50) / 10
        if score > best_score:
            best_text, best_score, best_angle = value, score, angle
        orientation_labels = re.findall(r'СВИДЕТЕЛЬСТВО|ГОСУДАРСТВЕН|МАРКА|МОДЕЛЬ|СОБСТВЕННИК|РЕГИСТРАЦ|КАТЕГОРИЯ',value.upper())
        if angle == 0 and (score >= 135 or len(orientation_labels) >= 3):
            break
    alternate = read(image.rotate(best_angle, expand=True), 11)
    fields = extract(best_text)
    for name, value in extract(alternate).items():
        if not fields[name]:
            fields[name] = value
    binary_text = ''
    owner_side = bool(re.search(r'СОБСТВЕННИК|ВЛАДЕЛЕЦ', best_text+alternate, re.I))
    if (not fields['reg_number'] and not owner_side) or (owner_side and not fields['owner']):
        binary.thumbnail((2400,2400))
        if max(binary.size)<2400:
            scale=2400/max(binary.size)
            binary=binary.resize((round(binary.width*scale),round(binary.height*scale)))
        binary_text = read(binary.rotate(best_angle,expand=True),6)
        cleaned=extract(binary_text)
        if not fields['reg_number'] and not owner_side:fields['reg_number']=cleaned['reg_number']
        owner_side = owner_side or bool(re.search(r'СОБСТВЕННИК|ВЛАДЕЛЕЦ',binary_text,re.I))
        if owner_side and not fields['owner']:fields['owner']=cleaned['owner']
    plate_text = ''
    if not fields['reg_number'] and not re.search(r'СОБСТВЕННИК|ВЛАДЕЛЕЦ', best_text+alternate, re.I):
        try:
            fields['reg_number'], plate_text = recognize_plate(image.rotate(best_angle, expand=True))
        except (subprocess.TimeoutExpired, RuntimeError):
            plate_text = 'Строку госномера не удалось прочитать; доступен ручной ввод.'
    vin_text,owner_text='',''
    oriented=image.rotate(best_angle,expand=True)
    if not owner_side and not fields['vin']:
        try:fields['vin'],vin_text=recognize_vin(oriented)
        except (RuntimeError,subprocess.TimeoutExpired):vin_text='Не удалось уверенно выделить VIN; сверьте по СТС.'
    if owner_side:
        try:
            owner_value,owner_text=recognize_owner(oriented,extract_owner)
            if owner_value:fields['owner']=owner_value
        except (RuntimeError,subprocess.TimeoutExpired):owner_text='Не удалось дополнительно прочитать собственника; сверьте по СТС.'
    return fields, best_text + '\n\n--- Дополнительный проход ---\n' + alternate + '\n\n--- Чёрно-белый проход ---\n' + binary_text + '\n\n--- Строка госномера ---\n' + plate_text + '\n\n--- Строка VIN ---\n' + vin_text + '\n\n--- Owner crop ---\n' + owner_text


def merge_sides(results):
    fields = dict.fromkeys(FIELDS, '')
    roles, notes = [], []
    evidence = {name:set() for name in FIELDS}
    titles = dict(zip(FIELDS, ('VIN','Госномер','Марка','Модель','Категория','Собственник','Год','Номер кузова','Номер шасси')))
    for values, text in results:
        if re.search(r'СОБСТВЕННИК|ВЛАДЕЛЕЦ', text, re.I):
            role = 'owner'
        elif values['reg_number'] or values['model'] or values['vin'] or values['category'] or re.search(r'МАРКА|КАТЕГОРИЯ|РЕГИСТРАЦИОН', text, re.I):
            role = 'vehicle'
        else:
            role = 'unknown'
        roles.append(role)
        if role=='owner' and 'OWNER_REVIEW_REQUIRED' in text:
            notes.append('Сведения о собственнике прочитаны частично. Проверьте и дополните их по СТС.')
        # Особые отметки на обороте тоже могут содержать VIN/номера: они
        # не должны заменять реквизиты с транспортной стороны.
        for name, value in values.items():
            if value and ((role == 'owner' and name == 'owner') or (role == 'vehicle' and name != 'owner')):
                evidence[name].add(value)
    for name, values in evidence.items():
        if len(values) == 1: fields[name] = next(iter(values))
        elif len(values) > 1: notes.append('На фотографиях разные значения поля «'+titles[name]+'». Проверьте, что загружены стороны одного СТС, и заполните поле вручную.')
    if not fields['reg_number'] and 'vehicle' in roles:
        notes.append('Госномер не удалось прочитать уверенно. Сверьте его с СТС и укажите вручную.')
    if 'owner' in roles and not fields['owner']:
        notes.append('Собственник не распознан. Укажите ФИО или название организации вручную по оборотной стороне СТС.')
    if 'unknown' in roles:
        notes.append('Не удалось определить одну из сторон СТС. Проверьте фотографию и заполненные поля.')
    if len(results) == 2 and 'owner' not in roles:
        notes.append('Сторона со сведениями о собственнике не определена. Проверьте, что выбраны обе стороны СТС.')
    return fields, notes, roles


def utcnow():
    return datetime.now(timezone.utc).isoformat()


def run_one():
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        job = c.execute("SELECT j.*,d.path FROM recognition_jobs j JOIN documents d ON d.id=j.document_id WHERE j.status='queued' AND j.available_at<=? ORDER BY j.id LIMIT 1", (time.time(),)).fetchone()
        if not job:
            return False
        c.execute("UPDATE recognition_jobs SET status='processing',model_id=(SELECT MAX(id) FROM model_versions),attempts=attempts+1,started_at=? WHERE id=?", (utcnow(), job['id']))
    start = time.monotonic()
    try:
        if not shutil.which('tesseract'):
            raise RuntimeError('Tesseract не установлен. Установите движок и языки rus/eng; доступен ручной ввод.')
        with db() as c:
            doc = c.execute('SELECT * FROM documents WHERE id=?', (job['document_id'],)).fetchone()
            images = image_rows(c, doc)
        results = []
        for side in images:
            with Image.open(DATA / side['path']) as image:
                values, text = recognize(image)
            results.append((values, text))
        fields, warnings, roles = merge_sides(results)
        raw_text = '\n\n'.join(f'--- Фото {index+1}: {roles[index]} ---\n'+result[1] for index,result in enumerate(results))
        if not any(fields.values()):
            raise RuntimeError('Поля не распознаны; загрузите чёткое фото документа или заполните вручную.')
        with db() as c:
            for name, value in fields.items():
                c.execute('INSERT INTO recognized_fields(job_id,name,original_value) VALUES(?,?,?)', (job['id'], name, value))
            for side, role in zip(images, roles):
                if side['id'] is not None:
                    c.execute('UPDATE document_images SET detected_role=? WHERE id=?', (role, side['id']))
            c.execute("UPDATE recognition_jobs SET status='completed',raw_text=?,warnings=?,completed_at=?,duration_ms=?,error=NULL WHERE id=?", (raw_text, json.dumps(warnings,ensure_ascii=False), utcnow(), (time.monotonic()-start)*1000, job['id']))
    except Exception as error:
        attempts = job['attempts'] + 1
        # Ошибки окружения не исправляются повторным запуском.
        retry = attempts < 3 and isinstance(error, (TimeoutError, subprocess.TimeoutExpired))
        with db() as c:
            c.execute('UPDATE recognition_jobs SET status=?,error=?,completed_at=?,available_at=? WHERE id=?', ('queued' if retry else 'failed', str(error)[:1500], utcnow(), time.time()+30, job['id']))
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
