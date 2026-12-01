from pathlib import Path
from io import BytesIO
from datetime import datetime, timedelta
import json, zipfile, re, html, math
import xml.etree.ElementTree as ET

TEMPLATE = Path('/template.xlsx')
MAIN_NS = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
NS = {'m': MAIN_NS}


def _shared_strings(z):
    out = []
    try:
        root = ET.fromstring(z.read('xl/sharedStrings.xml'))
    except KeyError:
        return out
    for si in root.findall('{%s}si' % MAIN_NS):
        out.append(''.join((t.text or '') for t in si.iter('{%s}t' % MAIN_NS)))
    return out


def _parse_value(cell, shared):
    t = cell.get('t', '')
    v = cell.find('{%s}v' % MAIN_NS)
    if t == 'inlineStr':
        return ''.join((x.text or '') for x in cell.iter('{%s}t' % MAIN_NS))
    if v is None or v.text in (None, ''):
        return None
    raw = v.text
    if t == 's':
        try:
            return shared[int(raw)]
        except Exception:
            return raw
    if t in ('str', 'e'):
        return raw
    if t == 'b':
        return raw == '1'
    try:
        n = float(raw)
        return int(n) if n.is_integer() else n
    except Exception:
        return raw


def _sheet_rows(z, path, shared):
    root = ET.fromstring(z.read(path))
    rows = []
    for row in root.findall('.//{%s}row' % MAIN_NS):
        vals = {}
        for c in row.findall('{%s}c' % MAIN_NS):
            ref = c.get('r', '')
            col = re.match(r'[A-Z]+', ref)
            if not col:
                continue
            vals[col.group(0)] = _parse_value(c, shared)
        rows.append((int(row.get('r', '0')), vals))
    return rows



def _cell_formula(z, sheet_path, ref):
    try:
        root = ET.fromstring(z.read(sheet_path))
        cell = root.find('.//{%s}c[@r="%s"]' % (MAIN_NS, ref))
        if cell is None:
            return ''
        f = cell.find('{%s}f' % MAIN_NS)
        return (f.text or '') if f is not None else ''
    except Exception:
        return ''

def _num(v, default=0.0):
    if v in (None, ''):
        return float(default)
    if isinstance(v, bool):
        return float(int(v))
    try:
        return float(str(v).replace(',', '.'))
    except Exception:
        return float(default)


def _as_text(v):
    return '' if v is None else str(v).strip()


def _parse_standing(value):
    if not value:
        return []
    if isinstance(value, list):
        return [
            {'qty': int(_num(x.get('qty'), 0)), 'fragment': _as_text(x.get('fragment'))}
            for x in value if _as_text(x.get('fragment'))
        ]
    out = []
    for part in str(value).split(' / '):
        s = part.strip()
        m = re.match(r'^(\d+(?:\.\d+)?)\s+(.+)$', s)
        if not m:
            continue
        out.append({'qty': int(float(m.group(1))), 'fragment': m.group(2).strip()})
    return out


def _code_for_name(name):
    u = str(name or '').upper()
    for code in ('QB2', 'EB2', 'QB', 'EB', 'HB', 'SB'):
        if code in u:
            return code
    return ''


def load_config():
    if not TEMPLATE.exists():
        return {'error': 'No se encontró template.xlsx.'}
    with zipfile.ZipFile(TEMPLATE) as z:
        shared = _shared_strings(z)

        # Sheet1: catálogo de cajas (columnas B:E).
        boxes = []
        for r, vals in _sheet_rows(z, 'xl/worksheets/sheet2.xml', shared):
            if r <= 1 or not vals.get('B'):
                continue
            boxes.append({
                'row': r,
                'name': str(vals.get('B')).strip(),
                'largo': _num(vals.get('C')),
                'ancho': _num(vals.get('D')),
                'alto': _num(vals.get('E')),
                'volumenStored': vals.get('F'),
                'code': _code_for_name(vals.get('B'))
            })

        # Fincas: B=Nombre, C=ID, D=Productos.
        farms = []
        for r, vals in _sheet_rows(z, 'xl/worksheets/sheet3.xml', shared):
            if r <= 1 or not vals.get('B'):
                continue
            farms.append({
                'name': str(vals.get('B')).strip(),
                'id': vals.get('C') if vals.get('C') is not None else '',
                'products': vals.get('D') if vals.get('D') is not None else ''
            })
        farms.sort(key=lambda x: x['name'].casefold())

        # Guias: A:F. UK workbook uses the Ecuador guide value in column D.
        guide_rows = _sheet_rows(z, 'xl/worksheets/sheet4.xml', shared)
        guias = []
        week = None
        sellers = []
        for r, vals in guide_rows:
            if r == 2 and vals.get('L') not in (None, ''):
                try:
                    week = int(float(vals.get('L')))
                except Exception:
                    week = vals.get('L')
            if r > 1 and vals.get('B') not in (None, ''):
                try:
                    serial = float(vals.get('B'))
                except Exception:
                    serial = None
                if serial is not None:
                    guias.append({
                        'row': r,
                        'dia': _as_text(vals.get('A')),
                        'fecha': serial,
                        'vuelos': _as_text(vals.get('C')),
                        'ecuador': vals.get('D') if vals.get('D') is not None else '',
                        'colombia': vals.get('E') if vals.get('E') is not None else '',
                        'llegada': _as_text(vals.get('F'))
                    })
            if r > 1 and vals.get('I') not in (None, ''):
                sellers.append({
                    'name': _as_text(vals.get('H')),
                    'fragment': _as_text(vals.get('I')),
                    'id': _as_text(vals.get('J'))
                })

        # Existing order rows are loaded from the uploaded weekly workbook.
        initial_rows = []
        test_rows = _sheet_rows(z, 'xl/worksheets/sheet1.xml', shared)
        for r, vals in test_rows:
            if r <= 1:
                continue
            if not any(vals.get(c) not in (None, '') for c in ('A', 'B', 'C', 'F', 'G')):
                continue
            date_value = _num(vals.get('M'), 0)
            guide_row = ''
            if date_value:
                found = next((g for g in guias if abs(g['fecha'] - date_value) < 1e-8), None)
                if found:
                    guide_row = found['row']
            initial_rows.append({
                'finca': _as_text(vals.get('A')),
                'qty': _as_text(vals.get('B')),
                'qtyAutoEmail': 'SendEmail' in _cell_formula(z, 'xl/worksheets/sheet1.xml', f'B{r}'),
                'box': _as_text(vals.get('C')),
                'cantidadMin': _as_text(vals.get('D')),
                'cantidadQB': _as_text(vals.get('E')),
                'variedad': _as_text(vals.get('F')),
                'nombre': _as_text(vals.get('G')),
                'po': _as_text(vals.get('H')),
                'cost': _as_text(vals.get('I')),
                'markup': str(_num(vals.get('J')) * 100) if vals.get('J') not in (None, '') else '25',
                'precio': _as_text(vals.get('K')),
                'guia': _as_text(vals.get('L')),
                'fecha': _as_text(vals.get('M')),
                'guideRow': guide_row,
                'origen': vals.get('O') if vals.get('O') is not None else 0,
                'boxFlag': vals.get('P') if vals.get('P') is not None else 1,
                'img': vals.get('Q') if vals.get('Q') is not None else 0,
                'sendEmail': str(vals.get('AB') or 'Y').strip().upper() not in ('N', 'NO', 'FALSE', '0'),
                'comments': _as_text(vals.get('AC')),
                'importDuty': _num(vals.get('X'), 0),
                'standingOrders': _parse_standing(vals.get('AE')),
                'costCalcRows': [],
                'costCalcTotal': False
            })

        import_duty = 0.0
        if len(test_rows) > 1:
            import_duty = _num(test_rows[1][1].get('X'), 0)

        return {
            'farms': farms,
            'boxes': boxes,
            'guias': guias,
            'sellers': sellers,
            'initialRows': initial_rows,
            'guideWeek': week,
            'firstDate': guias[0]['fecha'] if guias else None,
            'lastDate': guias[-1]['fecha'] if guias else None,
            'importDuty': import_duty,
            'currencyDivisor': 1.3,
            'baseCodes': [b['name'] for b in boxes],
            'country': 'UK'
        }


def load_config_json():
    return json.dumps(load_config(), ensure_ascii=False)


def xml_escape(s):
    return html.escape(str(s if s is not None else ''), quote=False)


def _num_text(value):
    if isinstance(value, bool):
        return '1' if value else '0'
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            return ''
        return format(value, '.15g')
    return str(value)


def cell_text(col, row, value, style=None):
    attrs = f' r="{col}{row}"'
    if style:
        attrs += f' s="{style}"'
    return f'<c{attrs} t="inlineStr"><is><t>{xml_escape(value)}</t></is></c>'


def cell_num(col, row, value, style=None):
    attrs = f' r="{col}{row}"'
    if style:
        attrs += f' s="{style}"'
    if value in (None, ''):
        return f'<c{attrs}/>'
    return f'<c{attrs}><v>{xml_escape(_num_text(value))}</v></c>'


def cell_formula(col, row, formula, style=None, cached=None, result_type=None, array=False):
    attrs = f' r="{col}{row}"'
    if style:
        attrs += f' s="{style}"'
    if result_type == 'str':
        attrs += ' t="str"'
    if array:
        attrs += ' cm="1"'
        fattrs = f' t="array" ref="{col}{row}"'
    else:
        fattrs = ''
    v = '<v/>' if cached is None else f'<v>{xml_escape(_num_text(cached))}</v>'
    return f'<c{attrs}><f{fattrs}>{xml_escape(formula)}</f>{v}</c>'


def _source_row_meta(sheet_xml):
    root = ET.fromstring(sheet_xml)
    row = root.find('.//{%s}row[@r="2"]' % MAIN_NS)
    styles = {}
    if row is not None:
        for c in row.findall('{%s}c' % MAIN_NS):
            col = re.match(r'[A-Z]+', c.get('r', ''))
            if col and c.get('s'):
                styles[col.group(0)] = c.get('s')
    return styles


def _round_up(n, digits=2):
    factor = 10 ** digits
    return math.ceil(float(n) * factor - 1e-12) / factor


def _selected_guide(data, cfg):
    selected = data.get('guideRow')
    fecha = _num(data.get('fecha'), 0)
    if selected not in (None, ''):
        for g in cfg['guias']:
            if str(g['row']) == str(selected) and (not fecha or abs(g['fecha'] - fecha) < 1e-8):
                return g
    if fecha:
        return next((g for g in cfg['guias'] if abs(g['fecha'] - fecha) < 1e-8), None)
    return None


def _standing_text(data):
    so = data.get('standingOrders', [])
    if isinstance(so, str):
        return so.strip()
    parts = []
    for x in so or []:
        qty = int(_num(x.get('qty'), 0))
        fragment = _as_text(x.get('fragment'))
        if qty >= 0 and fragment:
            parts.append(f'{qty} {fragment}')
    return ' / '.join(parts)


def _inventory_value(data, cfg):
    raw = _standing_text(data)
    if not raw:
        return ''
    sellers = {str(s.get('fragment', '')).strip().casefold(): str(s.get('id', '')).strip()
               for s in cfg.get('sellers', [])}
    week = cfg.get('guideWeek')
    try:
        odd = int(float(week)) % 2 == 1
    except Exception:
        odd = True
    upper_raw = raw.upper()
    if '(*IMPAR)' in upper_raw and not odd:
        return ''
    if '(*PAR)' in upper_raw and odd:
        return ''
    result = []
    for part in raw.replace('\xa0', ' ').split(' / '):
        s = part.strip()
        if not s:
            continue
        m = re.match(r'\s*(\d+(?:\.\d+)?)\s+(.+)', s)
        if not m:
            continue
        qty = int(float(m.group(1)))
        rawname = m.group(2).strip()
        name = rawname.split('[', 1)[0].split('(', 1)[0].strip()
        seller_id = sellers.get(name.casefold(), '')
        if seller_id and qty > 0:
            result.extend([seller_id] * qty)
    return (','.join(result) + ',') if result else ''


def _computed_values(data, cfg):
    box_name = _as_text(data.get('box'))
    box = next((b for b in cfg['boxes'] if b['name'].strip() == box_name), None)
    length = _num(box.get('largo')) if box else 0
    width = _num(box.get('ancho')) if box else 0
    height = _num(box.get('alto')) if box else 0
    volume = (length * width * height) / 6000 if box else 0
    cantidad_min = _num(data.get('cantidadMin'), 0)
    cantidad_qb = _num(data.get('cantidadQB'), cantidad_min)
    if not cantidad_qb:
        cantidad_qb = cantidad_min
    cost = _num(data.get('cost'), 0)
    markup_pct = _num(data.get('markup'), 0)
    qty = _num(data.get('qty'), 0)
    import_duty = _num(data.get('importDuty'), cfg.get('importDuty', 0))
    transport2 = _round_up(volume * 5.85, 2) if box else 0
    transport = _round_up(transport2 / cantidad_qb, 2) if cantidad_qb else 0
    duties = _round_up(cost * import_duty, 2)
    divisor = _num(cfg.get('currencyDivisor'), 1.3) or 1.3
    cost_gbp = (cost + transport) / divisor
    base = _round_up(duties + cost_gbp, 2)
    price = base / (1 - markup_pct / 100) / 0.97 if 0 <= markup_pct < 100 else 0
    total = cantidad_min * price * qty
    farm = next((f for f in cfg['farms'] if f['name'].strip() == _as_text(data.get('finca'))), None)
    finca_id = (farm or {}).get('id', '')
    guide = _selected_guide(data, cfg)
    guide_value = (guide or {}).get('ecuador', '')
    return {
        'transport': transport,
        'transport2': transport2,
        'largo': length,
        'ancho': width,
        'alto': height,
        'volumen': volume,
        'duties': duties,
        'costGBP': cost_gbp,
        'precio': price,
        'total': total,
        'fincaId': finca_id,
        'guia': guide_value,
        'fecha': (guide or {}).get('fecha', _num(data.get('fecha'), 0)),
        'inventarios': _inventory_value(data, cfg),
        'guideRow': (guide or {}).get('row')
    }


def _replace_sheet_data(sheet_xml, new_rows_xml, end_row):
    s = sheet_xml.decode('utf-8')
    header = re.search(r'<row r="1".*?</row>', s, re.S)
    if not header:
        raise RuntimeError('No se encontró el encabezado de la hoja test.')
    body = '<sheetData>' + header.group(0) + ''.join(new_rows_xml) + '</sheetData>'
    s = re.sub(r'<sheetData>.*?</sheetData>', body, s, count=1, flags=re.S)
    s = re.sub(r'<dimension ref="[^"]+"\s*/>', f'<dimension ref="A1:AE{end_row}"/>', s, count=1)
    return s.encode('utf-8')


def _update_table(table_xml, end_row):
    root = ET.fromstring(table_xml)
    root.set('ref', f'A1:AE{end_row}')
    af = root.find('{%s}autoFilter' % MAIN_NS)
    if af is not None:
        af.set('ref', f'A1:AE{end_row}')
    ET.register_namespace('', MAIN_NS)
    ET.register_namespace('mc', 'http://schemas.openxmlformats.org/markup-compatibility/2006')
    ET.register_namespace('xr', 'http://schemas.microsoft.com/office/spreadsheetml/2014/revision')
    ET.register_namespace('xr3', 'http://schemas.microsoft.com/office/spreadsheetml/2016/revision3')
    return ET.tostring(root, encoding='utf-8', xml_declaration=True)


def _get_inventory_formula(table_xml):
    root = ET.fromstring(table_xml)
    for tc in root.findall('.//{%s}tableColumn' % MAIN_NS):
        if tc.get('name') == 'Inventarios':
            f = tc.find('{%s}calculatedColumnFormula' % MAIN_NS)
            if f is not None and f.text:
                return f.text
    return ''


def _formula_for_row(formula, row):
    # The workbook's calculated-column formula is authored for row 2.
    return re.sub(r'\bAE2\b', f'AE{row}', formula or '')


def build_xlsx(rows, output_path='/output.xlsx'):
    if not isinstance(rows, list) or not rows:
        raise ValueError('Agrega al menos una fila antes de exportar.')
    cfg = load_config()
    if cfg.get('error'):
        raise ValueError(cfg['error'])

    with zipfile.ZipFile(TEMPLATE, 'r') as zin:
        source_sheet = zin.read('xl/worksheets/sheet1.xml')
        styles = _source_row_meta(source_sheet)
        table_xml = zin.read('xl/tables/table1.xml')
        inventory_formula = _get_inventory_formula(table_xml)
        new_rows = []

        for idx, data in enumerate(rows, start=2):
            finca = _as_text(data.get('finca'))
            box = _as_text(data.get('box'))
            cantidad_min = _num(data.get('cantidadMin'), 0)
            cantidad_qb = _num(data.get('cantidadQB'), cantidad_min) or cantidad_min
            qty = _num(data.get('qty'), 0)
            cost = _num(data.get('cost'), 0)
            markup_pct = _num(data.get('markup'), 0)
            po = _as_text(data.get('po'))
            variedad = _as_text(data.get('variedad'))
            nombre = _as_text(data.get('nombre'))
            comments = _as_text(data.get('comments'))
            guide = _selected_guide(data, cfg)
            missing = []
            for label, value in [
                ('Finca', finca), ('Qty', data.get('qty')), ('Type of Box', box),
                ('Cantidad_Min', data.get('cantidadMin')), ('Variedad', variedad),
                ('Nombre', nombre), ('Cost', data.get('cost')),
                ('Markup', data.get('markup')), ('Fecha Entrega', data.get('fecha'))
            ]:
                if str(value if value is not None else '').strip() == '':
                    missing.append(label)
            if missing:
                raise ValueError(f'Fila {idx - 1}: falta ' + ', '.join(missing))
            if qty < 0 or cantidad_min <= 0 or cantidad_qb <= 0 or cost < 0:
                raise ValueError(f'Fila {idx - 1}: Qty, Cantidad_Min, Cost deben ser valores válidos.')
            if markup_pct < 0 or markup_pct >= 100:
                raise ValueError(f'Fila {idx - 1}: Markup debe estar entre 0% y 99.99%.')
            if not guide:
                raise ValueError(f'Fila {idx - 1}: selecciona una fecha de entrega disponible en Guias.')

            standing_total = sum(max(0, int(_num(x.get('qty'), 0))) for x in (data.get('standingOrders') or []))
            if standing_total > qty + 1e-9:
                raise ValueError(f'Fila {idx - 1}: Standing Orders ({standing_total}) no puede superar Qty ({qty:g}).')

            computed = _computed_values(data, cfg)
            send_email = 'Y' if data.get('sendEmail', True) not in (False, 0, 'N', 'n', 'NO', 'no') else 'N'
            origin = data.get('origen', 0)
            box_flag = data.get('boxFlag', 1)
            img = data.get('img', 0)
            import_duty = _num(data.get('importDuty'), cfg.get('importDuty', 0))
            standing_text = _standing_text(data)

            cells = []
            cells.append(cell_text('A', idx, finca, styles.get('A')))
            if data.get('qtyAutoEmail'):
                cells.append(cell_formula('B', idx, 'IF(Table1[[#This Row],[SendEmail]]="Y", 1, 0)', styles.get('B'), qty))
            else:
                cells.append(cell_num('B', idx, qty, styles.get('B')))
            cells.append(cell_text('C', idx, box, styles.get('C')))
            cells.append(cell_num('D', idx, cantidad_min, styles.get('D')))
            cells.append(cell_num('E', idx, cantidad_qb, styles.get('E')))
            cells.append(cell_text('F', idx, variedad, styles.get('F')))
            cells.append(cell_text('G', idx, nombre, styles.get('G')))
            cells.append(cell_text('H', idx, po, styles.get('H')))
            cells.append(cell_num('I', idx, cost, styles.get('I')))
            cells.append(cell_num('J', idx, markup_pct / 100, styles.get('J')))
            price_formula = f'(((ROUNDUP((N{idx}+AD{idx}),2))/(1-J{idx})/0.97))'
            cells.append(cell_formula('K', idx, price_formula, styles.get('K'), computed['precio']))
            cells.append(cell_formula('L', idx, f'Guias!$D${computed["guideRow"]}', styles.get('L'), computed['guia'], 'str' if isinstance(computed['guia'], str) else None))
            cells.append(cell_formula('M', idx, f'Guias!$B${computed["guideRow"]}', styles.get('M'), computed['fecha']))
            cells.append(cell_formula('N', idx, f'ROUNDUP(Table1[[#This Row],[Cost]]*Table1[[#This Row],[Import Duties]],2)', styles.get('N'), computed['duties']))
            cells.append(cell_num('O', idx, origin, styles.get('O')))
            cells.append(cell_num('P', idx, box_flag, styles.get('P')))
            cells.append(cell_num('Q', idx, img, styles.get('Q')))
            cells.append(cell_formula('R', idx, f'ROUNDUP(($W{idx}/E{idx}),2)', styles.get('R'), computed['transport']))
            cells.append(cell_formula('S', idx, f'VLOOKUP(C{idx},Sheet1!B:C,2,FALSE)', styles.get('S'), computed['largo']))
            cells.append(cell_formula('T', idx, f'VLOOKUP($C{idx},Sheet1!B:E,3,FALSE)', styles.get('T'), computed['ancho']))
            cells.append(cell_formula('U', idx, f'VLOOKUP($C{idx},Sheet1!B:E,4,FALSE)', styles.get('U'), computed['alto']))
            cells.append(cell_formula('V', idx, f'IF(C{idx}<>"",((S{idx}*T{idx}*U{idx})/6000),"")', styles.get('V'), computed['volumen']))
            cells.append(cell_formula('W', idx, f'ROUNDUP(((V{idx}*5.85)),2)', styles.get('W'), computed['transport2']))
            cells.append(cell_num('X', idx, import_duty, styles.get('X')))
            total_formula = f'Table1[[#This Row],[Cantidad_Min]]*Table1[[#This Row],[Precio]]*Table1[[#This Row],[Qty]]'
            cells.append(cell_formula('Y', idx, total_formula, styles.get('Y'), computed['total']))
            cells.append(cell_formula('Z', idx, f'VLOOKUP(A{idx},Fincas!$B$1:$C$100,2,FALSE)', styles.get('Z'), computed['fincaId']))
            inv_formula = _formula_for_row(inventory_formula, idx)
            cells.append(cell_formula('AA', idx, inv_formula, styles.get('AA'), computed['inventarios'], 'str', array=True))
            cells.append(cell_text('AB', idx, send_email, styles.get('AB')))
            cells.append(cell_text('AC', idx, comments, styles.get('AC')))
            cost_gbp_formula = '(Table1[[#This Row],[Cost]]+Table1[[#This Row],[Transport]])/1.3'
            cells.append(cell_formula('AD', idx, cost_gbp_formula, styles.get('AD'), computed['costGBP']))
            cells.append(cell_text('AE', idx, standing_text, styles.get('AE')))
            new_rows.append(f'<row r="{idx}" spans="1:31">' + ''.join(cells) + '</row>')

        end_row = len(rows) + 1
        patched_sheet = _replace_sheet_data(source_sheet, new_rows, end_row)
        patched_table = _update_table(table_xml, end_row)

        wbxml = zin.read('xl/workbook.xml').decode('utf-8')
        if '<calcPr ' in wbxml:
            wbxml = re.sub(
                r'<calcPr ([^>]*)/>',
                lambda m: '<calcPr ' + re.sub(r'\s(?:calcMode|fullCalcOnLoad|forceFullCalc)="[^"]*"', '', m.group(1)) + ' calcMode="auto" fullCalcOnLoad="1" forceFullCalc="1"/>',
                wbxml, count=1
            )
        else:
            wbxml = wbxml.replace('</workbook>', '<calcPr calcMode="auto" fullCalcOnLoad="1" forceFullCalc="1"/></workbook>')
        rels = zin.read('xl/_rels/workbook.xml.rels').decode('utf-8')
        rels = re.sub(r'<Relationship[^>]+Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/calcChain"[^>]*/>', '', rels)
        ctype = zin.read('[Content_Types].xml').decode('utf-8')
        ctype = re.sub(r'<Override PartName="/xl/calcChain.xml"[^>]*/>', '', ctype)

        out = BytesIO()
        with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as zout:
            for info in zin.infolist():
                if info.filename == 'xl/calcChain.xml':
                    continue
                if info.filename == 'xl/worksheets/sheet1.xml':
                    data = patched_sheet
                elif info.filename == 'xl/tables/table1.xml':
                    data = patched_table
                elif info.filename == 'xl/workbook.xml':
                    data = wbxml.encode('utf-8')
                elif info.filename == 'xl/_rels/workbook.xml.rels':
                    data = rels.encode('utf-8')
                elif info.filename == '[Content_Types].xml':
                    data = ctype.encode('utf-8')
                else:
                    data = zin.read(info.filename)
                zout.writestr(info, data)
        result = out.getvalue()

    Path(output_path).write_bytes(result)
    return len(result)


def build_xlsx_to_file(rows_json, output_path='/output.xlsx'):
    rows = json.loads(rows_json) if isinstance(rows_json, str) else rows_json
    return build_xlsx(rows, output_path)
