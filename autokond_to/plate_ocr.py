"""Локальное распознавание строки госномера по координатам подписи в СТС."""
import csv
import io
import os
import re
import subprocess
from collections import Counter
from PIL import Image, ImageOps

LATIN = str.maketrans('АВЕКМНОРСТУХ', 'ABEKMHOPCTYX')
CYRILLIC = str.maketrans('ABEKMHOPCTYX', 'АВЕКМНОРСТУХ')
DIGITS = str.maketrans({'O':'0', 'I':'1', 'L':'1', 'S':'5', 'Z':'2', 'B':'8'})


def normalize_plate(text):
    value = re.sub(r'[\s.\-]', '', text.upper()).translate(LATIN)
    if len(value) not in (8, 9) or sum(ch.isdigit() for ch in value) < 3:
        return ''
    letters = (value[0] + value[4:6]).translate(str.maketrans({'0':'O', '8':'B'}))
    digits = (value[1:4] + value[6:]).translate(DIGITS)
    if not re.fullmatch('[ABEKMHOPCTYX]{3}', letters) or not digits.isdigit() or int(digits[3:]) == 0:
        return ''
    return (letters[0] + digits[:3] + letters[1:] + digits[3:]).translate(CYRILLIC)


def read(image, psm, lang='eng', tsv=False):
    stream = io.BytesIO()
    image.save(stream, format='PNG')
    command = ['tesseract', 'stdin', 'stdout', '-l', lang, '--psm', str(psm)]
    if tsv:
        command.append('tsv')
    else:
        command += ['-c', 'tessedit_char_whitelist=ABEKMHOPCTYXSZIL0123456789']
    result = subprocess.run(command, input=stream.getvalue(), capture_output=True, timeout=12,
                            env={**os.environ, 'OMP_THREAD_LIMIT':'1'})
    if result.returncode:
        raise RuntimeError(result.stderr.decode(errors='replace')[-1000:])
    return result.stdout.decode(errors='replace')


def plate_regions(image, table):
    words = [dict(x=int(w['left']), y=int(w['top']), w=int(w['width']), h=int(w['height']), text=w['text'])
             for w in csv.DictReader(io.StringIO(table), delimiter='\t',quoting=csv.QUOTE_NONE) if w.get('text','').strip() and int(w['height']) > 0]
    anchors = [w for w in words if re.search(r'ГОСУДАРСТВ|РЕГИСТРАЦ|ЗНАК', w['text'].upper())]
    regions = []
    for anchor in anchors:
        bottom = anchor['y']+anchor['h']
        nearby = [w for w in words if w['h'] <= 1.4*anchor['h'] and bottom-0.1*anchor['h'] <= w['y']+w['h']/2 <= bottom+1.9*anchor['h']]
        groups = []
        for word in sorted(nearby, key=lambda w:(w['y']+w['h']/2, w['x'])):
            center = word['y']+word['h']/2
            group = next((g for g in groups if abs(center-(g[0]['y']+g[0]['h']/2)) < max(word['h'],g[0]['h'])*0.55), None)
            if group is None: groups.append([word])
            else: group.append(word)
        for line in groups:
            chunks = []
            for word in sorted(line, key=lambda w:w['x']):
                if chunks and word['x']-(chunks[-1][-1]['x']+chunks[-1][-1]['w']) < 2.5*word['h']:
                    chunks[-1].append(word)
                else: chunks.append([word])
            for chunk in chunks:
                text = ''.join(w['text'] for w in chunk)
                if not 5 <= len(text) <= 14 or sum(ch.isdigit() for ch in text) < 2:
                    continue
                left=min(w['x'] for w in chunk);top=min(w['y'] for w in chunk)
                right=max(w['x']+w['w'] for w in chunk);end=max(w['y']+w['h'] for w in chunk)
                height=end-top
                if not 2.2 < (right-left)/height < 14: continue
                region=(max(0,int(left-height*.45)),max(0,int(top-height*.22)),min(image.width,int(right+height*.45)),min(image.height,int(end+height*.22)))
                if not any(abs(region[1]-r[1])<height/2 and abs(region[0]-r[0])<height for r in regions):regions.append(region)
    return regions[:4]


def recognize_plate(image):
    """Исправления похожих символов допускаются только в выделенной строке и при согласии двух проходов."""
    table = read(image, 11, lang='rus+eng', tsv=True)
    candidates = Counter()
    traces = []
    for region in plate_regions(image, table):
        crop = ImageOps.autocontrast(image.crop(region))
        scale = min(5, 120/max(1,crop.height))
        crop = crop.resize((round(crop.width*scale),round(crop.height*scale)), Image.Resampling.LANCZOS)
        votes = Counter()
        for candidate, psm in ((crop,7), (crop,13), (crop.point(lambda v:255 if v>140 else 0),7)):
            value = read(candidate, psm)
            traces.append(value.strip())
            # Не вырезаем произвольные 8–9 символов из VIN/других длинных номеров.
            found = {normalize_plate(v) for v in [value.strip(), *value.split()]}
            votes.update(v for v in found if v)
        for plate, count in votes.items():
            if count >= 2:candidates[plate] += count
    if len(candidates) == 1:
        return next(iter(candidates)), '\n'.join(traces)
    return '', '\n'.join(traces)
