"""Shared UI/API translations; language affects presentation, never validation."""
import json
import re
from pathlib import Path
TRANSLATIONS=json.loads((Path(__file__).resolve().parents[1]/'public/locales.json').read_text())
def language(value):
    return 'zh' if isinstance(value,str) and value.lower().split(',')[0].startswith('zh') else 'en'
def translate(message, locale='en', catalog=None):
    if language(locale) != 'zh':
        return message
    if message in TRANSLATIONS:
        return TRANSLATIONS[message]
    patterns=[
        (r'Maximum (\d+) (sticker|pin)s per customer in this drop, including collected items\.', 'Maximum {count} {type}s per customer in this drop, including collected items.', ['count','type']),
        (r'(.+) (sticker|pin) is currently unavailable\.', '{product} {type} is currently unavailable.', ['product','type'])]
    for pattern,key,fields in patterns:
        match=re.fullmatch(pattern,message)
        if match:
            values=dict(zip(fields,match.groups()))
            if 'type' in values: values['type']=TRANSLATIONS[values['type']]
            if 'product' in values and catalog:
                values['product']=next((v['nameZh'] for v in catalog['variants'] if v['name']==values['product']),values['product'])
            return TRANSLATIONS[key].format(**values)
    return message
