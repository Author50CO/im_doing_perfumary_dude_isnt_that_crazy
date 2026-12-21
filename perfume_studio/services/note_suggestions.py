"""Evidence-labelled five-position suggestions, including low-confidence fallbacks."""
import json
import re

POSITIONS=('Top','Top-Mid','Mid','Mid-Base','Base')

def estimate(name,metadata):
    description=' '.join(str(metadata.get(k,'')) for k in ('Odor Description','main_olfactive_family','olfactive_family','Fragrance Family','Olfactive Family'))
    text=(name+' '+description).lower()
    rules=[(r'musk|ambrox|amber|sandal|santal|vanill|benzoin|resinoid|vetiver|patchoul|cedar|oakmoss|evernyl|veramoss|coumarin|tonalid|galaxolid|habanolid|ambrettolid','Base'),
           (r'ionone|salicylate|lactone|suederal|cashmeran|orris|tobacco','Mid-Base'),
           (r'bergamot|lemon|lime|orange|grapefruit|mandarin|pinene|limonene|ethyl.*butyrate|ethyl.*acetate','Top'),
           (r'hexen|green|lavend|mint|rosemary|cardamom|linalool|linalol|dihydromyrc','Top-Mid'),
           (r'rose|jasmine|jasmin|hedione|floral|gerani|citronell|muguet|phenyl.*ethyl.*alcohol','Mid')]
    for pattern,position in rules:
        if re.search(pattern,text):return position,'Low','Estimated from material name and odor descriptors'
    return 'Mid','Low','Provisional midpoint; insufficient evidence for a more specific position'

def suggestion(name,metadata,url=''):
    claim=metadata.get('Classification') or metadata.get('Note Position') or ''
    match=re.search(r'\b(top and heart|heart and base|top|middle|heart|base) notes?\b',claim,re.I)
    if match:
        position={'top and heart':'Top-Mid','heart and base':'Mid-Base','heart':'Mid','middle':'Mid'}.get(match[1].lower(),match[1].title())
        return dict(position=position,method='Vendor sourced',confidence='High',reason=claim,source=metadata.get('classification_source') or url)
    position,confidence,reason=estimate(name,metadata)
    return dict(position=position,method='Estimated',confidence=confidence,reason=reason,source=url)

def describe(value):
    return f"{value['method']} | {value['confidence']} confidence | {value['reason']}"+ ('\n'+value['source'] if value.get('source') else '')
