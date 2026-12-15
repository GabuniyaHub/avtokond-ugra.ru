"""Совместимость старых одиночных документов с комплектом из двух сторон СТС."""


def image_rows(c, document):
    rows = [dict(r) for r in c.execute('SELECT * FROM document_images WHERE document_id=? ORDER BY position', (document['id'],))]
    return rows or [dict(document_id=document['id'], id=None, position=1, path=document['path'], media_type=document['media_type'], detected_role=None)]


def public_images(rows):
    names = {'vehicle':'Данные транспорта', 'owner':'Сведения о собственнике', 'unknown':'Сторона не определена'}
    return [{'id':f"{r['document_id']}:{r['id'] or 0}", 'document_id':r['document_id'], 'position':r['position'],
             'label':f"Фото {r['position']} · " + names.get(r.get('detected_role'), 'Сторона СТС'),
             'url':f"/api/documents/{r['document_id']}/images/{r['id']}/original" if r['id'] else f"/api/documents/{r['document_id']}/original"}
            for r in rows]
