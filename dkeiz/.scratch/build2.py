import json, os, sys
from openpyxl import load_workbook

d = r'D:\Users\Dkeiz_Dao\Desktop\ClipForge-Portable\dkeiz'
if os.path.exists(os.path.join(d, '~$HSK.xlsx')):
    sys.exit('LOCK FILE PRESENT - close Excel first')

wb = load_workbook(os.path.join(d, 'HSK.xlsx'), rich_text=True)
ws = wb['Sheet1']
sv = {r: v for r, v in json.load(open(os.path.join(d, '.scratch', 'sv.json'), encoding='utf-8'))}

missing = []
for r in range(2, 303):
    py = ws.cell(row=r, column=2).value
    if r not in sv:
        missing.append((r, 'no sv'))
        continue
    if not isinstance(py, str) or not py.strip():
        missing.append((r, f'empty pinyin {py!r}'))
        continue
    ws.cell(row=r, column=2).value = f'[{py}] [{sv[r]}]'

if missing:
    for m in missing: print('MISSING:', m)
wb.save(os.path.join(d, 'HSK.xlsx'))
print('saved, missing =', len(missing))
