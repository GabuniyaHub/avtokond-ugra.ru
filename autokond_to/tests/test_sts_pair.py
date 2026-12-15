import importlib
import io
import shutil
import sqlite3
import tarfile

from autokond_to.tests.test_workflow import authenticate
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont
import pytest
from autokond_to.app import app
from autokond_to.db import db
from autokond_to.ocr import FIELDS, extract, merge_sides, run_one
from autokond_to.plate_ocr import normalize_plate, recognize_plate


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    modules = [importlib.import_module(name) for name in ('autokond_to.db','autokond_to.app','autokond_to.ocr','autokond_to.vehicle_cards','autokond_to.maintenance')]
    for module in modules: monkeypatch.setattr(module, 'DATA', tmp_path/'data')
    legacy = tmp_path/'legacy.sqlite'
    with sqlite3.connect(legacy) as c:
        c.execute('CREATE TABLE buses(id INTEGER PRIMARY KEY,model TEXT,category TEXT,datetime TEXT,owner TEXT,reg_number TEXT)')
    monkeypatch.setenv('TO_LEGACY_DB', str(legacy))
    return tmp_path/'data'


def picture(color):
    stream=io.BytesIO();Image.new('RGB',(120,180),color).save(stream,format='PNG');return stream.getvalue()


def fields(**values):
    return dict(dict.fromkeys(FIELDS,''), **values)


def test_two_sides_one_document_owner_isolated_and_images_private(isolated, monkeypatch, tmp_path):
    vehicle = fields(vin='X0000000000000001',reg_number='А123ВС186',brand='ПАЗ',model='4234-05',category='D/M3')
    owner = fields(owner='ООО «Пример»',vin='X0000000000000002',reg_number='А999ВС186')
    # Обратный порядок: первая фотография — собственник.
    monkeypatch.setattr('autokond_to.ocr.recognize', lambda im: (owner,'СОБСТВЕННИК (владелец)') if im.getpixel((0,0))[0]>200 else (vehicle,'Регистрационный знак'))
    monkeypatch.setattr('autokond_to.ocr.shutil.which', lambda _: '/usr/bin/tesseract')
    files=[('file',('owner.png',picture('red'),'image/png')),('owner_file',('vehicle.png',picture('blue'),'image/png'))]
    with TestClient(app) as c:
        authenticate(c)
        result=c.post('/api/documents',files=files);assert result.status_code==200,result.text
        doc=result.json()['id'];assert result.json()['image_count']==2
        assert c.post('/api/documents',files=[('file',files[1][1]),('owner_file',files[0][1])]).json()=={'id':doc,'duplicate':True}
        assert len(c.get('/api/documents').json())==1
        assert run_one()
        recognition=c.get(f'/api/documents/{doc}/recognition').json()
        assert recognition['job']['status']=='completed'
        values={v['name']:v['original_value'] for v in recognition['fields']}
        assert values['owner']=='ООО «Пример»'
        assert values['vin']==vehicle['vin'] and values['reg_number']==vehicle['reg_number']
        assert 'собственнике' in recognition['images'][0]['label']
        assert 'транспорта' in recognition['images'][1]['label']
        assert len(recognition['images'])==2
        for side in recognition['images']:assert c.get(side['url']).status_code==200
        data={'request_key':'pair-confirm-test-12345','values':values,'datetime':'2026-12-17T09:30','mileage':10000,'result':'passed','conclusion':'Проверено'}
        assert c.post(f'/api/documents/{doc}/confirm',json=data).status_code==200
        identity=c.get('/api/vehicles').json()[0]['id']
        card=c.get(f'/api/vehicles/{identity}').json();assert len(card['photos'])==2
        assert len(card['inspections'])==1
        from autokond_to.maintenance import backup
        with tarfile.open(backup(tmp_path/'backups')) as archive:
            originals=[name for name in archive.getnames() if name.startswith('originals/')]
            assert len(originals)==2
        assert c.post('/api/users',json={'username':'othermech','password':'other-mechanic-pass-12345','roles':['mechanic']}).status_code==200
        authenticate(c,'othermech','other-mechanic-pass-12345')
        assert c.get(f'/api/documents/{doc}/recognition').status_code==404
        for side in recognition['images']:assert c.get(side['url']).status_code==404
        assert c.get(f'/api/vehicles/{identity}').json()['photos']==[]


def test_pair_validation_is_atomic_and_legacy_single_still_works(isolated):
    image=picture('blue')
    with TestClient(app) as c:
        authenticate(c)
        same=[('file',('a.png',image,'image/png')),('owner_file',('b.png',image,'image/png'))]
        assert c.post('/api/documents',files=same).status_code==422
        assert c.post('/api/documents',files=same+[('extra',('c.png',image,'image/png'))]).status_code==422
        bad=[same[0],('owner_file',('b.png',b'invalid','image/png'))]
        assert c.post('/api/documents',files=bad).status_code==400
        assert c.get('/api/documents').json()==[]
        assert not (isolated/'originals').exists()
        single=c.post('/api/documents',files=[same[0]]);assert single.status_code==200
        assert single.json()['image_count']==1
        # Документ прежней версии без строк document_images по-прежнему открывается.
        doc=single.json()['id']
        with db() as connection:connection.execute('DELETE FROM document_images WHERE document_id=?',(doc,))
        info=c.get(f'/api/documents/{doc}/recognition').json()
        assert info['images'][0]['url']==f'/api/documents/{doc}/original'
        assert c.get(info['images'][0]['url']).status_code==200


def test_conflicting_fronts_leave_plate_blank_and_owner_side_cannot_override():
    f1=fields(reg_number='А123ВС186',vin='X0000000000000001',model='4234')
    f2=fields(reg_number='А124ВС186',vin='X0000000000000002',model='4234')
    merged,notes,roles=merge_sides([(f1,'Марка модель'),(f2,'Марка модель')])
    assert merged['reg_number']=='' and merged['vin']=='' and notes
    merged,notes,roles=merge_sides([(fields(owner='Иванов Иван Иванович',vin=f2['vin']),'СОБСТВЕННИК (владелец)')])
    assert merged['owner']=='Иванов Иван Иванович' and merged['vin']==''


def test_plate_repairs_are_positional_and_never_cut_from_vin():
    assert extract('Регистрационный знакА123ВС 186')['reg_number']=='А123ВС186'
    assert normalize_plate('MSS30Y702')=='М553ОУ702'
    assert normalize_plate('A I23 BC I86')=='А123ВС186'
    assert normalize_plate('X0000000000000001')==''
    assert normalize_plate('arbitrary text')==''
    assert normalize_plate('А123ВС000')==''


def test_real_local_plate_line():
    if not shutil.which('tesseract'):pytest.skip('Tesseract not installed')
    image=Image.new('L',(1300,500),255)
    try:font=ImageFont.truetype('/System/Library/Fonts/Supplemental/Arial.ttf',40)
    except OSError:font=ImageFont.truetype('DejaVuSans.ttf',40)
    draw=ImageDraw.Draw(image)
    draw.text((40,80),'Государственный регистрационный номер',font=font,fill=0)
    draw.text((400,140),'A123BC186',font=font,fill=0)
    plate,trace=recognize_plate(image)
    assert plate=='А123ВС186',trace
