import hashlib
import io
import json
import os
import re
import secrets
import time
import warnings
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

from fastapi import Depends, FastAPI, File, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image
from pydantic import BaseModel, Field
from .db import DATA, audit, db, initialize, password_hash
from .ocr import FIELDS
from . import legacy, scheduling, groups
from .document_images import image_rows, public_images
from .vehicle_cards import VehicleUpdate, VehicleDelete, get_card, save_card, delete_card


@asynccontextmanager
async def lifespan(app):
    initialize()
    groups.setup()
    yield


app = FastAPI(title='Автоконд-ТО', lifespan=lifespan)


def user(request: Request):
    token = request.cookies.get('to_session', '')
    with db() as c:
        row = c.execute('SELECT u.* FROM users u JOIN sessions s ON s.user_id=u.id WHERE s.token_hash=? AND s.expires>? AND u.active=1', (hashlib.sha256(token.encode()).hexdigest(), time.time())).fetchone()
    if not row:
        raise HTTPException(401, 'Войдите в систему')
    if request.method not in ('GET', 'HEAD', 'OPTIONS'):
        if not secrets.compare_digest(request.headers.get('x-csrf-token', ''), hashlib.sha256((token+':csrf').encode()).hexdigest()):
            raise HTTPException(403, 'Обновите страницу: неверный CSRF-токен')
    if row['roles']=='organization' and not re.fullmatch(
            r'/api/(me|logout|schedule|fleet(/\d+)?|documents(/\d+/(recognition|original|images/\d+/original))?)',
            request.url.path):
        raise HTTPException(403,'Доступ только к кабинету организации')
    return dict(row)


def require(u, role):
    if role not in u['roles'].split(','):
        raise HTTPException(403, 'Недостаточно прав')


def document(c, doc_id, u):
    row = c.execute('SELECT * FROM documents WHERE id=?', (doc_id,)).fetchone()
    if not row or (row['uploaded_by'] != u['id'] and 'manager' not in u['roles'].split(',')):
        raise HTTPException(404, 'Документ не найден')
    return row


class Login(BaseModel):
    username: str = Field(max_length=100)
    password: str = Field(max_length=200)


@app.post('/api/login')
def login(data: Login, response: Response, request: Request):
    # Счётчик хранится в SQLite и переживает перезапуск API.
    key = request.client.host if request.client else 'unknown'
    with db() as c:
        c.execute('CREATE TABLE IF NOT EXISTS login_attempts(ip TEXT,time REAL)')
        c.execute('DELETE FROM login_attempts WHERE time<?', (time.time()-900,))
        if c.execute('SELECT count(*) FROM login_attempts WHERE ip=?', (key,)).fetchone()[0] >= 15:
            raise HTTPException(429, 'Слишком много попыток. Повторите через 15 минут')
        c.execute('INSERT INTO login_attempts VALUES(?,?)', (key, time.time()))
    with db() as c:
        u = c.execute('SELECT * FROM users WHERE username=? AND active=1', (data.username,)).fetchone()
        if not u or not secrets.compare_digest(password_hash(data.password, u['password_hash'].split(':')[0]), u['password_hash']):
            raise HTTPException(401, 'Неверный логин или пароль')
        token = secrets.token_urlsafe(32)
        c.execute('INSERT INTO sessions VALUES(?,?,?)', (hashlib.sha256(token.encode()).hexdigest(), u['id'], time.time()+28800))
        audit(c, u['id'], 'users', u['id'], 'login')
    response.set_cookie('to_session', token, httponly=True, secure=os.environ.get('TO_COOKIE_SECURE') == '1', samesite='strict', max_age=28800, path='/')
    return {'ok': True}


@app.get('/api/me')
def me(request: Request, u=Depends(user)):
    return {'id': u['id'], 'username': u['username'], 'roles': u['roles'].split(','), 'csrf': hashlib.sha256((request.cookies['to_session']+':csrf').encode()).hexdigest()}


@app.post('/api/logout')
def logout(request: Request, response: Response, u=Depends(user)):
    with db() as c:
        c.execute('DELETE FROM sessions WHERE token_hash=?', (hashlib.sha256(request.cookies['to_session'].encode()).hexdigest(),))
    response.delete_cookie('to_session', path='/')
    return {'ok': True}


@app.post('/api/documents')
async def upload(request: Request, file: UploadFile = File(...), owner_file: UploadFile | None = File(default=None), u=Depends(user)):
    if u['roles'] != 'organization':
        require(u, 'mechanic')
    if u['roles']=='organization':
        import shutil
        if shutil.disk_usage(DATA).free < 96*1024**2:
            raise HTTPException(507,'Недостаточно места для СТС. Обратитесь к диспетчеру')
    form = await request.form()
    uploads = [(key, value) for key, value in form.multi_items() if hasattr(value, 'filename')]
    if len(uploads) > 2 or any(key not in ('file', 'owner_file') for key, _ in uploads) or len({key for key, _ in uploads}) != len(uploads):
        raise HTTPException(422, 'Загрузите до двух разных сторон СТС одного автомобиля')
    pictures = []
    for incoming in (file, owner_file):
        if incoming is None or not incoming.filename:
            continue
        content = await incoming.read(10*1024*1024+1)
        await incoming.close()
        if len(content) > 10*1024*1024:
            raise HTTPException(413, 'Максимальный размер каждой фотографии — 10 МБ')
        try:
            with warnings.catch_warnings():
                warnings.simplefilter('error', Image.DecompressionBombWarning)
                with Image.open(io.BytesIO(content)) as image:
                    fmt = image.format
                    if fmt not in ('JPEG', 'PNG') or image.width*image.height > 24000000:
                        raise ValueError()
                    image.verify()
        except Exception:
            raise HTTPException(400, 'Каждая сторона СТС должна быть целым JPEG/PNG до 24 мегапикселей')
        pictures.append({'content':content, 'sha256':hashlib.sha256(content).hexdigest(), 'format':fmt})
    if not pictures:
        raise HTTPException(422, 'Добавьте фотографию СТС')
    if len({p['sha256'] for p in pictures}) != len(pictures):
        raise HTTPException(422, 'Выбрана одна и та же фотография. Нужны разные стороны одного СТС')
    digest = pictures[0]['sha256'] if len(pictures) == 1 else hashlib.sha256(('sts-pair:'+':'.join(sorted(p['sha256'] for p in pictures))).encode()).hexdigest()
    created = []
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        existing = c.execute('SELECT id FROM documents WHERE uploaded_by=? AND sha256=?', (u['id'], digest)).fetchone()
        if existing:
            return {'id': existing['id'], 'duplicate': True}
        directory = DATA / 'originals'
        directory.mkdir(mode=0o700, exist_ok=True)
        try:
            for picture in pictures:
                picture['path'] = 'originals/' + secrets.token_hex(24) + ('.jpg' if picture['format'] == 'JPEG' else '.png')
                picture['media_type'] = 'image/jpeg' if picture['format'] == 'JPEG' else 'image/png'
                path = DATA / picture['path']
                with path.open('xb') as output:
                    created.append(path)
                    output.write(picture['content'])
                path.chmod(0o600)
            primary = pictures[0]
            doc_id = c.execute('INSERT INTO documents(uploaded_by,sha256,path,media_type) VALUES(?,?,?,?)', (u['id'], digest, primary['path'], primary['media_type'])).lastrowid
            for position, picture in enumerate(pictures, 1):
                c.execute('INSERT INTO document_images(document_id,position,sha256,path,media_type) VALUES(?,?,?,?,?)', (doc_id, position, picture['sha256'], picture['path'], picture['media_type']))
            job_id = c.execute("INSERT INTO recognition_jobs(document_id,model_id,initiated_by,status) VALUES(?,(SELECT MAX(id) FROM model_versions),?,'queued')", (doc_id, u['id'])).lastrowid
            audit(c, u['id'], 'documents', doc_id, 'upload', after={'image_count':len(pictures)})
            c.commit()
        except Exception:
            for path in created:
                path.unlink(missing_ok=True)
            raise
    return {'id': doc_id, 'job_id': job_id, 'duplicate': False, 'image_count':len(pictures)}


@app.get('/api/documents')
def documents(u=Depends(user)):
    with db() as c:
        return [dict(row) for row in c.execute("SELECT d.id,d.created_at,CASE WHEN EXISTS(SELECT 1 FROM inspections i WHERE i.document_id=d.id) THEN 'confirmed' ELSE j.status END AS status,j.error FROM documents d LEFT JOIN recognition_jobs j ON j.id=(SELECT MAX(id) FROM recognition_jobs WHERE document_id=d.id) WHERE d.uploaded_by=? OR ? ORDER BY d.id DESC LIMIT 200", (u['id'], int('manager' in u['roles'].split(','))))]


@app.get('/api/documents/{doc_id}/original')
def original(doc_id: int, u=Depends(user)):
    with db() as c:
        doc = document(c, doc_id, u)
        audit(c, u['id'], 'documents', doc_id, 'view_original')
    return FileResponse(DATA/doc['path'], media_type=doc['media_type'], headers={'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'})


@app.get('/api/documents/{doc_id}/images/{image_id}/original')
def side_original(doc_id: int, image_id: int, u=Depends(user)):
    with db() as c:
        document(c, doc_id, u)
        image = c.execute('SELECT * FROM document_images WHERE id=? AND document_id=?', (image_id, doc_id)).fetchone()
        if not image or not (DATA/image['path']).is_file():
            raise HTTPException(404, 'Фотография не найдена')
        audit(c, u['id'], 'documents', doc_id, 'view_original', after={'image_id':image_id})
    return FileResponse(DATA/image['path'], media_type=image['media_type'], headers={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'})


@app.get('/api/documents/{doc_id}/recognition')
def recognition(doc_id: int, u=Depends(user)):
    with db() as c:
        doc = document(c, doc_id, u)
        images = public_images(image_rows(c, doc))
        job = c.execute('SELECT * FROM recognition_jobs WHERE document_id=? ORDER BY id DESC LIMIT 1', (doc_id,)).fetchone()
        fields = [dict(r) for r in c.execute('SELECT * FROM recognized_fields WHERE job_id=?', (job['id'],))] if job else []
        inspection = c.execute('SELECT id FROM inspections WHERE document_id=?', (doc_id,)).fetchone()
    return {'job': dict(job) if job else None, 'fields': fields, 'inspection_id': inspection['id'] if inspection else None, 'images':images, 'warnings':json.loads(job['warnings']) if job else []}


@app.post('/api/documents/{doc_id}/retry')
def retry(doc_id: int, u=Depends(user)):
    require(u, 'mechanic')
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        document(c, doc_id, u)
        if c.execute('SELECT 1 FROM inspections WHERE document_id=?', (doc_id,)).fetchone():
            raise HTTPException(409, 'Осмотр уже подтверждён')
        if c.execute("SELECT 1 FROM recognition_jobs WHERE document_id=? AND status IN ('queued','processing')", (doc_id,)).fetchone():
            raise HTTPException(409, 'Задание уже выполняется')
        job = c.execute("INSERT INTO recognition_jobs(document_id,model_id,initiated_by,status) VALUES(?,(SELECT MAX(id) FROM model_versions),?,'queued')", (doc_id, u['id'])).lastrowid
        audit(c, u['id'], 'recognition_jobs', job, 'retry')
    return {'id': job}


class Confirmation(BaseModel):
    request_key: str = Field(min_length=16, max_length=100)
    values: dict[str, str]
    datetime: str
    mileage: int | None = Field(default=None, ge=0, le=10000000)
    result: str | None = None
    remarks: str = Field(default='', max_length=4000)
    conclusion: str | None = Field(default=None, max_length=4000)


@app.post('/api/documents/{doc_id}/confirm')
def confirm(doc_id: int | None, data: Confirmation, u=Depends(user)):
    require(u, 'mechanic')
    values = {name: data.values.get(name, '').strip() for name in FIELDS}
    for name in ('reg_number', 'brand', 'model', 'category', 'owner'):
        if not values[name] or len(values[name]) > (400 if name == 'owner' else 200):
            raise HTTPException(422, 'Заполните поле: ' + {'reg_number':'Госномер','brand':'Марка','model':'Модель','category':'Категория','owner':'Собственник'}[name])
    values['reg_number'] = values['reg_number'].upper().replace(' ', '')
    if not re.fullmatch(r'[АВЕКМНОРСТУХ]\d{3}[АВЕКМНОРСТУХ]{2}\d{2,3}', values['reg_number']):
        raise HTTPException(422, 'Госномер: например А123ВС72, кириллицей')
    values['vin']=values['vin'].upper()
    if values['vin'] and not re.fullmatch(r'[A-HJ-NPR-Z0-9]{17}', values['vin']):
        raise HTTPException(422, 'VIN должен содержать 17 латинских букв и цифр')
    if not re.fullmatch(r'(?:[ABCDE](?:/M[123])?|M[123])', values['category']):
        raise HTTPException(422, 'Категория: например D/M3')
    # Год исключён из пользовательской формы; прежние значения в БД сохраняем.
    values['year'] = ''
    if data.result not in (None, '', 'passed', 'failed'):
        raise HTTPException(422, 'Выберите допустимый результат осмотра')
    digest = hashlib.sha256(json.dumps(data.model_dump(), sort_keys=True).encode()).hexdigest()
    with db() as c:
        attached = scheduling.attach_registry(c)
        c.execute('BEGIN IMMEDIATE')
        if doc_id is not None:
            document(c, doc_id, u)
        allowed_categories = json.loads(c.execute("SELECT values_json FROM dictionaries WHERE name='categories'").fetchone()[0])
        if values['category'] not in allowed_categories and values['category'] not in ('A','B','C','D','E','M1','M2','M3'):
            raise HTTPException(422, 'Категория отсутствует в справочнике. Обратитесь к ответственному сотруднику')
        existing = c.execute('SELECT * FROM inspections WHERE request_key=?', (data.request_key,)).fetchone()
        if existing:
            if existing['document_id'] != doc_id or existing['request_hash'] != digest or existing['mechanic_id'] != u['id']:
                raise HTTPException(409, 'Ключ запроса уже использован для других данных')
            return {'id': existing['id'], 'duplicate': True}
        if c.execute('SELECT 1 FROM inspections WHERE document_id=?', (doc_id,)).fetchone():
            raise HTTPException(409, 'Этот документ уже подтверждён')
        if c.execute("SELECT 1 FROM recognition_jobs WHERE document_id=? AND status IN ('queued','processing')", (doc_id,)).fetchone():
            raise HTTPException(409, 'Дождитесь завершения распознавания')
        requested = scheduling.validate_requested(data.datetime)
        offered = scheduling.suggestion(c, requested.date().isoformat(), attached)
        if offered['datetime'] != requested.isoformat(timespec='minutes'):
            raise HTTPException(409, {'message':'Это время уже занято или доступно более раннее место. Проверьте предложенное время и сохраните запись заново.', 'appointment':offered})
        before = c.execute('SELECT * FROM vehicles WHERE reg_number=?', (values['reg_number'],)).fetchone()
        if before and before['vin'] and values['vin'] and before['vin'] != values['vin']:
            raise HTTPException(409, 'У автомобиля с этим госномером другой VIN')
        c.execute('INSERT INTO vehicles(vin,reg_number,brand,model,category,owner,year,body_number,chassis_number) VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(reg_number) DO UPDATE SET vin=COALESCE(excluded.vin,vehicles.vin),brand=excluded.brand,model=excluded.model,category=excluded.category,owner=excluded.owner', tuple(values[k] or None for k in FIELDS))
        vehicle_id = c.execute('SELECT id FROM vehicles WHERE reg_number=?', (values['reg_number'],)).fetchone()['id']
        c.execute('UPDATE documents SET vehicle_id=? WHERE id=?', (vehicle_id, doc_id))
        inspection_id = c.execute('INSERT INTO inspections(vehicle_id,document_id,mechanic_id,datetime,mileage,result,remarks,conclusion,status,confirmed_at,request_key,request_hash) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)', (vehicle_id, doc_id, u['id'], offered['datetime'], data.mileage, data.result or None, data.remarks, data.conclusion or None, 'confirmed' if data.result else 'scheduled', datetime.now().isoformat() if data.result else None, data.request_key, digest)).lastrowid
        job = c.execute('SELECT id FROM recognition_jobs WHERE document_id=? ORDER BY id DESC LIMIT 1', (doc_id,)).fetchone()
        if job:
            for name, value in values.items():
                if not c.execute('SELECT 1 FROM recognized_fields WHERE job_id=? AND name=?', (job['id'], name)).fetchone():
                    c.execute('INSERT INTO recognized_fields(job_id,name,original_value) VALUES(?,?,NULL)', (job['id'], name))
                c.execute('UPDATE recognized_fields SET verified_value=?,status=\'verified\',verified_by=?,verified_at=CURRENT_TIMESTAMP WHERE job_id=? AND name=?', (value, u['id'], job['id'], name))
        audit(c, u['id'], 'vehicles', vehicle_id, 'upsert', dict(before) if before else None, values)
        audit(c, u['id'], 'inspections', inspection_id, 'confirm' if data.result else 'schedule', after=data.model_dump())
    return {'id': inspection_id, 'duplicate': False}


@app.get('/api/schedule')
def schedule(date: str | None = None, u=Depends(user)):
    with db() as c:
        return scheduling.suggestion(c, date)


@app.post('/api/inspections/manual')
def manual_inspection(data: Confirmation, u=Depends(user)):
    return confirm(None, data, u)


@app.get('/api/vehicles')
def vehicles(q: str = '', u=Depends(user)):
    with db() as c:
        current = [dict(r, source='current') for r in c.execute('SELECT * FROM vehicles WHERE reg_number LIKE ? OR vin LIKE ? OR owner LIKE ? ORDER BY id DESC LIMIT 200', ('%'+q+'%',)*3)]
    numbers = {v['reg_number'].replace(' ', '').upper() for v in current}
    return (current + [v for v in legacy.vehicles(q) if v['reg_number'].replace(' ', '').upper() not in numbers])[:200]


@app.get('/api/vehicles/{identity}')
def vehicle_card(identity: str, u=Depends(user)):
    return get_card(identity, u)


@app.put('/api/vehicles/{identity}')
def update_vehicle_card(identity: str, data: VehicleUpdate, u=Depends(user)):
    if not set(u['roles'].split(',')) & {'manager', 'mechanic'}:
        raise HTTPException(403, 'Недостаточно прав')
    return save_card(identity, data, u)


@app.delete('/api/vehicles/{identity}')
def delete_vehicle_card(identity: str, data: VehicleDelete, u=Depends(user)):
    if not set(u['roles'].split(',')) & {'manager', 'mechanic'}:
        raise HTTPException(403, 'Недостаточно прав')
    return delete_card(identity, data, u)


@app.get('/api/inspections')
def inspections(q: str = '', u=Depends(user)):
    with db() as c:
        current = [dict(r, source='current') for r in c.execute('SELECT i.*,v.reg_number,v.brand,v.model,v.owner,u.username mechanic FROM inspections i JOIN vehicles v ON v.id=i.vehicle_id JOIN users u ON u.id=i.mechanic_id WHERE v.reg_number LIKE ? OR v.owner LIKE ? ORDER BY i.datetime DESC LIMIT 200', ('%'+q+'%',)*2)]
    return sorted(current + legacy.inspections(q), key=lambda r: r['datetime'], reverse=True)[:200]


class UserInput(BaseModel):
    username: str = Field(min_length=3, max_length=100)
    password: str = Field(min_length=12, max_length=200)
    roles: list[str]


@app.get('/api/users')
def users(u=Depends(user)):
    require(u, 'manager')
    with db() as c:
        return [dict(r) for r in c.execute('SELECT id,username,roles,active FROM users')]


@app.post('/api/users')
def create_user(data: UserInput, u=Depends(user)):
    require(u, 'manager')
    if not data.roles or not set(data.roles) <= {'manager', 'mechanic'}:
        raise HTTPException(422, 'Выберите допустимые роли')
    with db() as c:
        if c.execute('SELECT 1 FROM users WHERE username=?', (data.username,)).fetchone():
            raise HTTPException(409, 'Логин занят')
        identity = c.execute('INSERT INTO users(username,password_hash,roles) VALUES(?,?,?)', (data.username, password_hash(data.password), ','.join(data.roles))).lastrowid
        audit(c, u['id'], 'users', identity, 'create', after={'username': data.username, 'roles': data.roles})
    return {'id': identity}


class UserUpdate(BaseModel):
    roles: list[str]
    active: bool
    password: str | None = Field(default=None, min_length=12, max_length=200)


@app.put('/api/users/{identity}')
def update_user(identity: int, data: UserUpdate, u=Depends(user)):
    require(u, 'manager')
    if identity == u['id'] or not data.roles or (data.roles != ['organization'] and not set(data.roles) <= {'manager', 'mechanic'}):
        raise HTTPException(422, 'Свою учётную запись здесь менять нельзя; проверьте роли')
    with db() as c:
        if not c.execute('SELECT 1 FROM users WHERE id=?', (identity,)).fetchone():
            raise HTTPException(404)
        external = c.execute('SELECT 1 FROM fleet_accounts WHERE uid=?',(identity,)).fetchone()
        if bool(external) != (data.roles == ['organization']):
            raise HTTPException(409,'Нельзя менять тип учётной записи организации')
        c.execute('UPDATE users SET roles=?,active=? WHERE id=?', (','.join(data.roles), data.active, identity))
        if data.password:
            c.execute('UPDATE users SET password_hash=? WHERE id=?', (password_hash(data.password), identity))
        c.execute('DELETE FROM sessions WHERE user_id=?', (identity,))
        audit(c, u['id'], 'users', identity, 'update_permissions', after={'roles': data.roles, 'active': data.active})
    return {'ok': True}


@app.get('/api/status')
def status(u=Depends(user)):
    require(u, 'manager')
    with db() as c:
        return {'jobs': [dict(r) for r in c.execute('SELECT status,count(*) count FROM recognition_jobs GROUP BY status')], 'models': [dict(r) for r in c.execute('SELECT * FROM model_versions')], 'audit': [dict(r) for r in c.execute('SELECT * FROM audit_log ORDER BY id DESC LIMIT 100')]}


@app.get('/api/dictionaries')
def dictionaries(u=Depends(user)):
    with db() as c:
        return {r['name']: json.loads(r['values_json']) for r in c.execute('SELECT * FROM dictionaries')}


@app.put('/api/dictionaries/categories')
def categories(values: list[str], u=Depends(user)):
    require(u, 'manager')
    if not values or any(not re.fullmatch(r'[ABCDE]/M[123]', v) for v in values):
        raise HTTPException(422, 'Некорректные категории')
    with db() as c:
        c.execute('UPDATE dictionaries SET values_json=? WHERE name=\'categories\'', (json.dumps(values),))
        audit(c, u['id'], 'dictionaries', 1, 'update', after=values)
    return {'ok': True}


groups.install(app, user, require)
app.mount('/', StaticFiles(directory=Path(__file__).parent/'web', html=True), name='workspace')
