import shutil
from PIL import Image,ImageDraw,ImageFont
import pytest
from autokond_to import field_ocr
from autokond_to.ocr import extract_owner,extract,merge_sides,FIELDS


def test_vin_has_exact_length_and_never_guesses_missing_symbols():
    assert field_ocr.clean_vin('Х0000000000000001')=='X0000000000000001'
    assert field_ocr.clean_vin('X00000000000000001')==''
    assert field_ocr.clean_vin('X00000000000000O1')==''
    assert field_ocr.clean_vin('X00000000000001')==''


def test_owner_cleaning_keeps_names_and_drops_transliteration_and_noise():
    owner=extract_owner('СОБСТВЕННИК (владелец)\n| ИВАНОВ\nIVANOV\nИВАН\nIVAN\nИВАНОВИЧ m oo\nРеспублика, край, область\nАдрес')
    assert owner=='ИВАНОВ ИВАН ИВАНОВИЧ'
    assert extract('СОБСТВЕННИК (владелец) Иванов Иван Иванович\nРеспублика')['owner']=='Иванов Иван Иванович'


def test_owner_crop_only_uses_agreeing_words(monkeypatch):
    monkeypatch.setattr(field_ocr,'words',lambda image:[{'text':'СОБСТВЕННИК','x':10,'y':10,'w':200,'h':20},{'text':'Республика','x':10,'y':170,'w':200,'h':20}])
    readings=iter(['КОМИТЕТ ПО УПРАВЛЕНИЮ\nНЕЧИТАЕМАЯСТРОКА','КОМИТЕТ ПО УПРАВЛЕНИЮ\nИСКАЖЕННАЯСТРОКА'])
    monkeypatch.setattr(field_ocr,'read',lambda *args,**kwargs:next(readings))
    owner,trace=field_ocr.recognize_owner(Image.new('L',(700,400),255),extract_owner)
    assert owner=='КОМИТЕТ ПО УПРАВЛЕНИЮ' and 'OWNER_REVIEW_REQUIRED' in trace
    fields=dict.fromkeys(FIELDS,'');fields['owner']=owner
    merged,notes,roles=merge_sides([(fields,'СОБСТВЕННИК\n'+trace)])
    assert merged['owner']==owner and notes and roles==['owner']


def test_real_vin_line_is_read_locally():
    if not shutil.which('tesseract'):pytest.skip('Tesseract not installed')
    image=Image.new('L',(1300,500),255)
    try:font=ImageFont.truetype('/System/Library/Fonts/Supplemental/Arial.ttf',40)
    except OSError:font=ImageFont.truetype('DejaVuSans.ttf',40)
    draw=ImageDraw.Draw(image)
    draw.text((40,80),'Идентификационный номер (VIN)',font=font,fill=0)
    draw.text((140,145),'X0000000000000001',font=font,fill=0)
    value,trace=field_ocr.recognize_vin(image)
    assert value=='X0000000000000001',trace
