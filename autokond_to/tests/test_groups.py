from fastapi.testclient import TestClient
from autokond_to.app import app
from autokond_to.db import db
from autokond_to.tests.test_workflow import authenticate,upload


def test_fleet(tmp_path,monkeypatch):
    for module in ('db','app'):
        monkeypatch.setattr('autokond_to.'+module+'.DATA',tmp_path)

    with TestClient(app) as staff, TestClient(app) as org:
        authenticate(staff)
        private=upload(staff).json()['id']
        assert staff.post('/api/fleet/accounts',json=dict(name='Парк',login='park1',password='unique-pass-123')).status_code==200
        authenticate(org,'park1','unique-pass-123')
        assert org.get('/api/vehicles').status_code==403
        assert org.get(f'/api/documents/{private}/recognition').status_code==404
        day='2027-04-01'
        def submit(doc):
            return org.post('/api/fleet/0',json=dict(action='submit',day=day,items=[dict(doc=doc)]))
        assert submit(private).status_code==409
        doc=upload(org).json()['id']
        rid=submit(doc).json()
        path=f'/api/fleet/{rid}'
        assert org.post(path,json=dict(action='verify',revision=1)).status_code==403
        item=dict(doc=doc,reg_number='А969ВЕ186',brand='ГАЗ',model='123',category='D',owner='Парк')
        def change(action,revision,expected=200,**kw):
            r=staff.post(path,json=dict(action=action,revision=revision,**kw))
            assert r.status_code==expected,r.text
        change('verify',1,items=[item])
        change('wait',2)
        change('offer',3,start=day+'T08:00')
        assert org.post(path,json=dict(action='accept',revision=4)).status_code==200
        change('book',3,409,start=day+'T08:00')
        change('move',5,start=day+'T08:30',reason='По просьбе')
        assert day+'T08:30' not in org.get('/api/fleet?day='+day).json()['free']
        change('cancel',6,reason='Отмена')
        assert len(org.get('/api/fleet?day='+day).json()['free'])==18

        with db() as c:
            second=c.execute("INSERT INTO documents(uploaded_by,sha256,path,media_type) SELECT uploaded_by,'other','other',media_type FROM documents WHERE id=?",(doc,)).lastrowid
        rid=org.post('/api/fleet/0',json=dict(action='submit',day=day,items=[dict(doc=doc),dict(doc=second)])).json()
        path=f'/api/fleet/{rid}'
        change('verify',1,items=[item,dict(item,doc=second,reg_number='А969ВЕ187')])
        change('book',2,409,start=day+'T16:30')
        assert len(staff.get('/api/inspections').json())==1
        change('book',2,start=day+'T08:00')
        assert len(org.get('/api/fleet?day='+day).json()['free'])==16
