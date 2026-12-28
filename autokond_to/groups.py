"""Group requests share the existing inspection calendar and transaction lock."""
import json
import re
import uuid
from datetime import datetime, timedelta
from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field
from . import scheduling as cal
from .db import db, audit, password_hash


def setup():
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS fleet_accounts(
            uid INTEGER PRIMARY KEY REFERENCES users(id), name TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS fleet_requests(
            id INTEGER PRIMARY KEY, org TEXT NOT NULL, uid INTEGER, day TEXT NOT NULL,
            state TEXT NOT NULL, revision INTEGER DEFAULT 0, items TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS fleet_events(
            id INTEGER PRIMARY KEY, request_id INTEGER, message TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP);
        """)


class Account(BaseModel):
    name: str = Field(min_length=2,max_length=200)
    login: str = Field(min_length=3,max_length=100)
    password: str = Field(min_length=12,max_length=200)


class Change(BaseModel):
    action: str
    org: str = Field(default='',max_length=200)
    day: str = ''
    items: list[dict] = Field(default_factory=list,max_length=18)
    revision: int = 0
    start: str = ''
    reason: str = Field(default='',max_length=500)


def slots(c, day, attached=False):
    cal.suggestion(c,day,attached)
    busy = cal.occupied(c,attached)
    return [datetime.combine(datetime.fromisoformat(day).date(),t) for t in cal.TIMES
            if datetime.combine(datetime.fromisoformat(day).date(),t) not in busy
            and datetime.combine(datetime.fromisoformat(day).date(),t)>=cal.now().replace(tzinfo=None)]


def check(ok, msg='Заявка изменилась. Обновите страницу'):
    if not ok:
        raise HTTPException(409,msg)


def install(app,user,require):
    @app.post('/api/fleet/accounts')
    def account(data:Account,u=Depends(user)):
        require(u,'manager')
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            check(not c.execute('SELECT id FROM users WHERE username=?',(data.login,)).fetchone(),'Логин занят')
            uid=c.execute("INSERT INTO users(username,password_hash,roles) VALUES(?,?,'organization')",
                          (data.login,password_hash(data.password))).lastrowid
            c.execute('INSERT INTO fleet_accounts VALUES(?,?)',(uid,data.name))
            audit(c,u['id'],'users',uid,'organization_created',after=data.name)
            return uid

    @app.get('/api/fleet')
    def listing(day:str,u=Depends(user)):
        with db() as c:
            org=c.execute('SELECT name FROM fleet_accounts WHERE uid=?',(u['id'],)).fetchone()
            if not org:
                require(u,'manager')
            rows=[]
            for row in c.execute('SELECT * FROM fleet_requests WHERE uid=? OR ? ORDER BY id DESC',(u['id'],int(not org))):
                r=dict(row)
                r['items']=json.loads(r['items'])
                for item in r['items']:
                    for key in ('key','mechanic','inspection'):
                        item.pop(key,None)
                r['events']=[dict(e) for e in c.execute('SELECT created,message FROM fleet_events WHERE request_id=? ORDER BY id DESC',(r['id'],))]
                if r['state']=='Записана' and timedelta(0)<=cal.parse_local(r['items'][0]['time'])-cal.now().replace(tzinfo=None)<=timedelta(days=1):
                    r['events'].insert(0,dict(created=cal.now().astimezone(__import__('datetime').timezone.utc).strftime('%Y-%m-%d %H:%M'),message='До приёма осталось меньше суток'))
                rows.append(r)
            return dict(org=org[0] if org else '',requests=rows,
                        free=[x.isoformat(timespec='minutes') for x in slots(c,day)],
                        next=cal.suggestion(c,day)['date'])

    @app.post('/api/fleet/{rid}')
    def change(rid:int,data:Change,u=Depends(user)):
        with db() as c:
            attached=cal.attach_registry(c)
            c.execute('BEGIN IMMEDIATE')
            org=c.execute('SELECT name FROM fleet_accounts WHERE uid=?',(u['id'],)).fetchone()
            if not org:
                require(u,'manager')
            action=data.action
            check(rid or action=='submit','Выберите заявку')
            old=None
            if rid:
                old=c.execute('SELECT * FROM fleet_requests WHERE id=? AND (uid=? OR ?)',(rid,u['id'],int(not org))).fetchone()
                check(old and old['revision']==data.revision)
                state=old['state']
                items=json.loads(old['items'])
                day=old['day']
            if action=='submit':
                check(not rid or old['uid']==u['id'])
                check(not rid or state=='Уточнение')
                name=org[0] if org else data.org.strip()
                check(name and data.items and data.day,'Укажите организацию, четверг и транспорт')
                day=data.day
                slots(c,day,attached)
                items=[]
                for item in data.items:
                    doc=item.get('doc')
                    check(type(doc)==int and c.execute('SELECT id FROM documents WHERE id=? AND (uploaded_by=? OR ?)',(doc,u['id'],int(not org))).fetchone(),'Проверьте комплект СТС')
                    check(doc not in [i['doc'] for i in items],'Комплект выбран дважды')
                    items.append(dict(doc=doc))
                state='На проверке'
                if not rid:
                    rid=c.execute('INSERT INTO fleet_requests(org,uid,day,state,items) VALUES(?,?,?,?,?)',
                                  (name,u['id'],day,state,'[]')).lastrowid
            elif action=='clarify':
                require(u,'manager')
                check(rid and state=='На проверке' and data.reason.strip(),'Укажите причину возврата')
                state='Уточнение'
            elif action=='verify':
                require(u,'manager')
                require(u,'mechanic')
                check(rid and state=='На проверке' and len(items)==len(data.items))
                for i,v in zip(items,data.items):
                    check(v.get('doc')==i['doc'])
                    for k in ('reg_number','brand','model','category','owner','vin'):
                        val=v.get(k,'')
                        check(isinstance(val,str) and len(val)<=400 and (val.strip() or k=='vin'),'Проверьте реквизиты')
                        i[k]=val.strip()
                    i['vin']=i['vin'].upper()
                    i['reg_number']=i['reg_number'].upper().replace(' ','')
                    check(re.fullmatch('[АВЕКМНОРСТУХ][0-9]{3}[АВЕКМНОРСТУХ]{2}[0-9]{2,3}',i['reg_number']),'Проверьте госномер')
                    check(not i['vin'] or re.fullmatch('[A-HJ-NPR-Z0-9]{17}',i['vin']),'Проверьте VIN')
                    check(re.fullmatch('[ABCDE](/M[123])?|M[123]',i['category']),'Проверьте категорию')
                    i['mechanic']=u['id']
                    job=c.execute('SELECT id FROM recognition_jobs WHERE document_id=? ORDER BY id DESC LIMIT 1',(i['doc'],)).fetchone()
                    if job:
                        for k in ('reg_number','brand','model','category','owner','vin'):
                            c.execute("UPDATE recognized_fields SET verified_value=?,verified_by=?,verified_at=CURRENT_TIMESTAMP,status='verified' WHERE job_id=? AND name=?",(i[k],u['id'],job[0],k))
                for key in ('reg_number','vin'):
                    values=[i[key] for i in items if i[key]]
                    check(len(values)==len(set(values)),'Автомобиль повторяется')
                state='Согласована'
            elif action=='wait':
                require(u,'manager')
                check(rid and state=='Согласована')
                state='Лист ожидания'
            elif action=='offer':
                require(u,'manager')
                check(state=='Лист ожидания' and old['uid']!=u['id'])
                start=cal.validate_requested(data.start)
                available=slots(c,start.date().isoformat(),attached)
                check(all(start+timedelta(minutes=30*n) in available for n in range(len(items))),'Блок уже занят')
                items[0]['offer']=data.start
                state='Предложено место'
            elif action=='decline':
                check(state=='Предложено место')
                items[0].pop('offer',None)
                state='Лист ожидания'
            elif action in ('book','move','cancel','finish','accept'):
                if action=='accept':
                    check(org and state=='Предложено место')
                    data.start=items[0].pop('offer')
                    action='book'
                    state='Лист ожидания'
                else:
                    require(u,'manager')
                check(rid and (state in ('Согласована','Лист ожидания') if action=='book' else state=='Записана'))
                if action in ('move','cancel'):
                    check(data.reason.strip(),'Укажите причину')
                if action!='book':
                    for i in items:
                        check(c.execute("SELECT id FROM inspections WHERE id=? AND request_key=? AND status='scheduled' AND datetime=?",
                                        (i['inspection'],i['key'],i['time'])).fetchone(),'Запись была изменена или удалена')
                if action=='finish':
                    check(cal.parse_local(items[-1]['time'])<=cal.now().replace(tzinfo=None),'Визит ещё не начался')
                    state='Визит завершён'
                elif action=='cancel':
                    for i in items:
                        c.execute("UPDATE inspections SET status='cancelled' WHERE id=?",(i['inspection'],))
                    state='Отменена'
                else:
                    start=cal.validate_requested(data.start)
                    day=start.date().isoformat()
                    available=set(slots(c,day,attached))
                    if action=='move':
                        available.update(cal.parse_local(i['time']) for i in items)
                    for n,i in enumerate(items):
                        dt=start+timedelta(minutes=30*n)
                        check(dt in available and dt.time() in cal.TIMES,'Нет непрерывного блока мест. Выберите другое время')
                        i['time']=dt.isoformat(timespec='minutes')
                        if action=='move':
                            c.execute('UPDATE inspections SET datetime=? WHERE id=?',(i['time'],i['inspection']))
                            continue
                        matches=c.execute("SELECT * FROM vehicles WHERE reg_number=? OR (vin=? AND vin!='')",(i['reg_number'],i['vin'])).fetchall()
                        check(len(matches)<=1,'Конфликт VIN и номера')
                        if matches:
                            v=matches[0]
                            check(all(v[k]==i[k] for k in ('reg_number','brand','model','category','owner')) and (not i['vin'] or v['vin']==i['vin']),'Реквизиты отличаются. Сверьте карточку транспорта')
                            vid=v['id']
                        else:
                            vid=c.execute('INSERT INTO vehicles(reg_number,vin,brand,model,category,owner) VALUES(?,?,?,?,?,?)',
                                          (i['reg_number'],i['vin'] or None,i['brand'],i['model'],i['category'],i['owner'])).lastrowid
                        check(c.execute('UPDATE documents SET vehicle_id=? WHERE id=? AND (vehicle_id IS NULL OR vehicle_id=?)',(vid,i['doc'],vid)).rowcount,'СТС связано с другим ТС')
                        used=c.execute('SELECT vehicle_id FROM inspections WHERE document_id=?',(i['doc'],)).fetchone()
                        check(not used or used[0]==vid)
                        i['key']=uuid.uuid4().hex
                        i['inspection']=c.execute("INSERT INTO inspections(vehicle_id,document_id,mechanic_id,datetime,remarks,request_key,request_hash) VALUES(?,?,?,?,?,?,?)",
                            (vid,None if used else i['doc'],i['mechanic'],i['time'],f'Заявка №{rid}',i['key'],i['key'])).lastrowid
                    state='Записана'
            else:
                raise HTTPException(422,'Неизвестная операция')
            c.execute('UPDATE fleet_requests SET state=?,day=?,items=?,revision=revision+1 WHERE id=?',(state,day,json.dumps(items),rid))
            message=('Перенос' if action=='move' else state)+' · '+day+' '+items[0].get('offer',items[0].get('time','')[11:])+' '+data.reason
            c.execute('INSERT INTO fleet_events(request_id,message) VALUES(?,?)',(rid,message.strip()))
            audit(c,u['id'],'fleet_requests',rid,action,dict(old) if old else None,dict(state=state,items=items,reason=data.reason))
            return rid
