"""Получасовые записи по четвергам: 08:00–16:30, время рабочего кабинета."""
import os
import sqlite3
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo
from fastapi import HTTPException
from . import legacy

ZONE = ZoneInfo(os.environ.get('TO_TIMEZONE', 'Asia/Almaty'))
TIMES = tuple(time(8+index//2, (index%2)*30) for index in range(18))


def now():
    return datetime.now(ZONE)


def parse_local(value):
    try:
        parsed = datetime.fromisoformat(str(value).replace('Z','+00:00'))
        if parsed.tzinfo is not None:parsed=parsed.astimezone(ZONE).replace(tzinfo=None)
        return parsed
    except (ValueError,TypeError):
        return None


def attach_registry(c):
    path=legacy.database_path()
    if not path.exists() and not os.environ.get('TO_LEGACY_DB'):return False
    try:c.execute('ATTACH DATABASE ? AS schedule_registry',(path.resolve().as_uri()+'?mode=rw',))
    except sqlite3.OperationalError:raise HTTPException(503,'Прежний реестр недоступен. Запись временно невозможна')
    return True


def occupied(c, attached=False):
    values=[row[0] for row in c.execute("SELECT datetime FROM inspections WHERE status!='cancelled'")]
    if attached:
        values += [row[0] for row in c.execute('SELECT datetime FROM schedule_registry.buses')]
    else:
        path=legacy.database_path()
        if path.exists() or os.environ.get('TO_LEGACY_DB'):
            try:
                with sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=5) as old:
                    values += [row[0] for row in old.execute('SELECT datetime FROM buses')]
            except sqlite3.Error:raise HTTPException(503,'Не удалось проверить занятые места в прежнем реестре')
    return {parsed for value in values if (parsed:=parse_local(value)) is not None}


def suggestion(c, requested=None, attached=False):
    current=now().astimezone(ZONE).replace(tzinfo=None)
    if requested:
        try:day=date.fromisoformat(requested)
        except ValueError:raise HTTPException(422,'Выберите корректную дату')
        if day.weekday()!=3:raise HTTPException(422,'Приём проводится только по четвергам')
        if day<current.date():raise HTTPException(422,'Нельзя выбрать прошедший четверг')
    else:
        day=current.date()+timedelta(days=(3-current.weekday())%7)
    booked=occupied(c,attached)
    for _ in range(260):
        free=[datetime.combine(day,value) for value in TIMES if datetime.combine(day,value)>=current and datetime.combine(day,value) not in booked]
        if free:
            chosen=free[0]
            return {'datetime':chosen.isoformat(timespec='minutes'),'date':day.isoformat(),'time':chosen.strftime('%H:%M'),
                    'free_slots':len(free),'capacity':18,'timezone':str(ZONE),'today':current.date().isoformat(),
                    'requested_date':requested,'moved':bool(requested and day.isoformat()!=requested)}
        try:day+=timedelta(days=7)
        except OverflowError:break
    raise HTTPException(409,'Свободных мест не найдено. Обратитесь к ответственному сотруднику')


def validate_requested(value):
    parsed=parse_local(value)
    if parsed is None:raise HTTPException(422,'Выберите дату и время записи')
    if parsed.weekday()!=3:raise HTTPException(422,'Приём проводится только по четвергам')
    if parsed.time() not in TIMES:raise HTTPException(422,'Записи доступны с 08:00 до 16:30 с шагом 30 минут')
    if parsed<now().astimezone(ZONE).replace(tzinfo=None):raise HTTPException(422,'Нельзя записаться на прошедшее время')
    return parsed
