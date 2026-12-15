"""Чтение отдельных областей VIN/собственника локальным Tesseract."""
import csv
import io
import os
import re
import subprocess
from collections import Counter
from PIL import Image,ImageOps

VIN_ALPHABET='ABCDEFGHJKLMNPRSTUVWXYZ0123456789'
VIN_HOMOGLYPHS=str.maketrans('АВЕКМНОРСТУХ','ABEKMHOPCTYX')


def clean_vin(value):
    value=re.sub(r'\s+','',value.upper()).translate(VIN_HOMOGLYPHS)
    return value if re.fullmatch(r'[A-HJ-NPR-Z0-9]{17}',value) else ''


def read(image,psm=6,lang='rus+eng',alphabet=None,tsv=False):
    stream=io.BytesIO();image.save(stream,format='PNG')
    command=['tesseract','stdin','stdout','-l',lang,'--psm',str(psm)]
    if alphabet:command+=['-c','tessedit_char_whitelist='+alphabet]
    if tsv:command.append('tsv')
    result=subprocess.run(command,input=stream.getvalue(),capture_output=True,timeout=15,env={**os.environ,'OMP_THREAD_LIMIT':'1'})
    if result.returncode:raise RuntimeError(result.stderr.decode(errors='replace')[-1000:])
    return result.stdout.decode(errors='replace')


def words(image):
    return [dict(text=row['text'],x=int(row['left']),y=int(row['top']),w=int(row['width']),h=int(row['height']))
            for row in csv.DictReader(io.StringIO(read(image,tsv=True)),delimiter='\t',quoting=csv.QUOTE_NONE)
            if row.get('text','').strip() and int(row['height'])>0]


def vin_regions(table,image):
    anchors=[w for w in table if re.search(r'VIN|ИДЕНТИФИКА',w['text'],re.I)]
    result=[]
    for anchor in anchors:
        bottom=anchor['y']+anchor['h']
        nearby=[w for w in table if bottom-0.1*anchor['h']<=w['y']+w['h']/2<=bottom+2*anchor['h'] and w['h']<=1.5*anchor['h']]
        for word in nearby:
            token=re.sub(r'[^A-ZА-ЯЁ0-9]','',word['text'].upper())
            if not 15<=len(token)<=20 or sum(c.isdigit() for c in token)<4:continue
            margin=word['h']*.3
            region=(max(0,int(word['x']-margin)),max(0,int(word['y']-margin)),min(image.width,int(word['x']+word['w']+margin)),min(image.height,int(word['y']+word['h']+margin)))
            if region not in result:result.append(region)
    return result[:2]


def recognize_vin(image):
    votes=Counter();traces=[]
    for region in vin_regions(words(image),image):
        crop=ImageOps.autocontrast(image.crop(region));scale=min(4,140/max(1,crop.height))
        crop=crop.resize((round(crop.width*scale),round(crop.height*scale)),Image.Resampling.LANCZOS)
        local=Counter()
        for candidate,psm in ((crop,7),(crop,13),(crop.point(lambda v:255 if v>140 else 0),7)):
            text=read(candidate,psm,lang='eng',alphabet=VIN_ALPHABET).strip();traces.append(text)
            normalized=clean_vin(text)
            if normalized:local[normalized]+=1
        for value,count in local.items():
            if count>=2:votes[value]+=count
    return (next(iter(votes)) if len(votes)==1 else ''),'\n'.join(traces)


def owner_region(table,image):
    headings=[w for w in table if re.search(r'СОБСТВЕННИК',w['text'],re.I) and not w['text'].endswith(',')]
    if not headings:return None
    header=min(headings,key=lambda w:w['y']);top=header['y']+header['h']
    stops=[w['y'] for w in table if w['y']>top and re.search(r'РЕСПУБЛИК|СУБЪЕКТ|КРАЙ|ОБЛАСТЬ|ХАНТЫ',w['text'],re.I)]
    bottom=min(stops) if stops else min(image.height,top+int(image.height*.28))
    if bottom-top<header['h']:return None
    return (max(0,int(header['x']-header['h']*.5)),top,min(image.width,int(image.width*.98)),bottom)


def recognize_owner(image,extract_owner):
    region=owner_region(words(image),image)
    if not region:return '', ''
    crop=ImageOps.autocontrast(image.crop(region));traces=[];candidates=[]
    for candidate in (crop,crop.point(lambda v:255 if v>130 else 0)):
        text=read(candidate,6);traces.append(text);value=extract_owner('СОБСТВЕННИК (владелец)\n'+text)
        if value:candidates.append(value)
    if not candidates:return '', '\n---\n'.join(traces)
    tokens=[value.split() for value in candidates]
    prefix=[]
    for group in zip(*tokens):
        canonical=[re.sub(r'[^А-ЯЁа-яё0-9-]','',token).casefold() for token in group]
        if len(set(canonical))!=1:break
        prefix.append(group[0])
    value=' '.join(prefix) if len(candidates)>1 else candidates[0]
    partial=len(candidates)<2 or any(len(prefix)<len(words) for words in tokens)
    trace=('OWNER_REVIEW_REQUIRED\n' if partial else '')+'\n---\n'.join(traces)
    return value,trace
