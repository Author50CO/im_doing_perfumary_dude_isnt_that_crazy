"""Editable, lossless TXT boundary between OCR and database import."""
import csv
import io
import math
from dataclasses import replace
from pathlib import Path
from perfume_studio.services.formula_io import ImportedFormula,ImportedFormulaRow
from perfume_studio.services.inventory_enrichment import parse_inventory_line

IMAGE_EXTENSIONS={'.png','.jpg','.jpeg','.bmp','.tif','.tiff','.webp'}
HEADERS=['Ingredient','Amount','Stock %','CAS']


def read_image_draft(path):
    from PIL import Image,ImageOps
    from perfume_studio.services.legacy_gcms_ocr import extract_image
    with Image.open(path) as image:
        result=extract_image(ImageOps.exif_transpose(image),Path(path).name)
    rows=[]
    for item in result.rows:
        parsed=parse_inventory_line(item['name'])
        absolute=item.get('percent_abs');relative=item.get('percent_rel')
        # The Formulair weight column is the weighed stock, including diluent.
        # Keeping that basis lets the existing normalizer apply concentration once.
        form_layout='% rel' in result.text.lower() and '% abs' in result.text.lower()
        if form_layout and 'solvent' in item['name'].lower():continue
        value=item.get('weight') if form_layout else absolute if absolute is not None else relative if relative is not None else item.get('weight')
        if value is None:continue
        rows.append(ImportedFormulaRow(parsed.name,value,item.get('predilution_pct') or parsed.predilution_pct,
                                       parsed.solvent,item.get('cas') or parsed.cas))
    draft=ImportedFormula(Path(path).stem,rows,source=Path(path).name,unit='analysis',warnings=result.warnings)
    return draft,result.text


def normalized_txt(formula):
    buffer=io.StringIO();writer=csv.writer(buffer,delimiter='\t',lineterminator='\n')
    writer.writerow(HEADERS)
    for row in formula.rows:
        writer.writerow([row.name,format(row.raw_value,'.15g'),format(row.predilution_pct,'.15g'),row.cas])
    return buffer.getvalue()


def parse_review_txt(text,template,name=None):
    reader=csv.reader(io.StringIO(text.lstrip('\ufeff')),delimiter='\t')
    try:headers=next(reader)
    except StopIteration:raise ValueError('The normalized TXT is empty.')
    if [x.strip() for x in headers]!=HEADERS:
        raise ValueError('Keep the four tab-separated headings: Ingredient, Amount, Stock %, CAS.')
    sources={row.name:row for row in template.rows}
    rows=[]
    for line,values in enumerate(reader,2):
        if not any(x.strip() for x in values):continue
        if len(values)!=4:raise ValueError(f'Line {line}: expected four tab-separated columns.')
        ingredient,amount,stock,cas=[x.strip() for x in values]
        if not ingredient:raise ValueError(f'Line {line}: ingredient name is missing.')
        try:value=float(amount.replace(',','.'));pct=float(stock.replace(',','.'))
        except ValueError:raise ValueError(f'Line {line}: amount and stock % must be numbers.')
        if not math.isfinite(value) or value<=0:raise ValueError(f'Line {line}: amount must be a finite, positive number. Remove unused rows.')
        if not math.isfinite(pct) or not 0<pct<=100:raise ValueError(f'Line {line}: stock % must be greater than 0 and at most 100.')
        parsed=parse_inventory_line(ingredient)
        original=sources.get(ingredient)
        if original:
            rows.append(replace(original,name=parsed.name,raw_value=value,predilution_pct=pct,cas=cas or parsed.cas))
        else:
            rows.append(ImportedFormulaRow(parsed.name,value,pct,parsed.solvent,cas or parsed.cas))
    if not rows or not any(row.raw_value>0 for row in rows):raise ValueError('Enter at least one ingredient with a positive amount.')
    if not math.isfinite(sum(row.raw_value for row in rows)):raise ValueError('The amount total is too large.')
    title=(name if name is not None else template.name).strip()
    if not title:raise ValueError('Enter a formula name.')
    return replace(template,name=title,rows=rows)
