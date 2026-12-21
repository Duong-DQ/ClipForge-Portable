import json, os, copy
from openpyxl import load_workbook
from openpyxl.cell.rich_text import CellRichText, TextBlock
from openpyxl.cell.text import InlineFont
from openpyxl.styles import Alignment

base = r'D:\Users\Dkeiz_Dao\Desktop\ClipForge-Portable\dkeiz'
f = os.path.join(base, 'HSK.xlsx')
if os.path.exists(f[:-5] + '.xlsx'):  # noop
    pass
lock = os.path.join(base, '~$HSK.xlsx')
if os.path.exists(lock):
    raise SystemExit('LOCK FILE PRESENT: close Excel and re-run')

content = {}
for b in ('b1.json', 'b2.json', 'b3.json'):
    for row, vi, zh, vs in json.load(open(os.path.join(base, '.scratch', b), encoding='utf-8')):
        assert row not in content, f'duplicate row {row}'
        content[row] = (vi, zh, vs)
missing = [r for r in range(2, 303) if r not in content]
print('missing rows:', missing)
assert not missing

wb = load_workbook(f, rich_text=True)
ws = wb['Sheet1']

def copy_font(c):
    ft = c.font
    return dict(name=ft.name, size=ft.size, bold=ft.bold,
                color=ft.color.rgb if ft.color else None,
                italic=ft.italic, underline=ft.underline)

h = ws['E1']
for col, name in (('F', 'Ví dụ'), ('G', 'Nghĩa câu')):
    c = ws[f'{col}1']
    c.value = name
    c.font = copy.copy(h.font); c.fill = copy.copy(h.fill)
    c.border = copy.copy(h.border); c.alignment = copy.copy(h.alignment)

align = Alignment(vertical='center', wrap_text=True)
fail = []
for row in range(2, 303):
    vi, zh, vs = content[row]
    w = ws.cell(row=row, column=1).value
    if w is None or str(w) not in zh:
        fail.append((row, w, zh)); continue
    w = str(w)
    ref = copy_font(ws.cell(row=row, column=1))
    i = zh.index(w)
    red_font = InlineFont(rFont=ref['name'], sz=ref['size'], color='FFFF0000')
    rt = CellRichText(
        *([zh[:i]] if i else []),
        TextBlock(red_font, w),
        *([zh[i + len(w):]] if i + len(w) < len(zh) else []),
    )
    for col, val in (('E', vi), ('F', rt), ('G', vs)):
        c = ws[f'{col}{row}']
        c.value = val
        if not isinstance(val, CellRichText):
            fnt = ws[f'{col}{row}'].font
            if not fnt or fnt.name is None:
                c.font = copy_font(ws.cell(row=row, column=1))
        c.alignment = copy.copy(align)
    ws[f'F{row}'].alignment = copy.copy(align)

print('failures:', fail)
assert not fail
wb.save(f)
print('saved OK', len(content), 'rows')
