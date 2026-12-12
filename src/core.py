import csv
import io
import json

from tabulate import tabulate

MAX_CHARS = 5_000_000
MAX_ERRORS = 20
DELIMITERS = {',': ',', ';': ';', 'tab': '\t', '|': '|'}
IN_FORMATS = ('auto', 'json', 'csv')
OUT_FORMATS = ('csv', 'json', 'markdown', 'validate')

csv.field_size_limit(MAX_CHARS + 1)


def _detect(text, fmt):
    if fmt != 'auto':
        return fmt
    return 'json' if text.lstrip()[:1] in ('[', '{') else 'csv'


def _cell(value):
    if value is None:
        return ''
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, (int, float, str)):
        return str(value)
    return json.dumps(value, ensure_ascii=False)


def _flatten(obj, prefix, out):
    if isinstance(obj, dict) and obj:
        for k, v in obj.items():
            _flatten(v, f'{prefix}.{k}', out)
    elif isinstance(obj, list) and obj:
        for i, v in enumerate(obj):
            _flatten(v, f'{prefix}.{i}', out)
    else:
        out[prefix] = obj


def _row_from(item, nested):
    if isinstance(item, dict):
        out = {}
        for k, v in item.items():
            if nested:
                _flatten(v, str(k), out)
            else:
                out[str(k)] = v
        return out
    return {'value': item}


def _parse_json(text):
    try:
        return json.loads(text), None
    except json.JSONDecodeError as e:
        return None, f'Invalid JSON: {e.msg} at line {e.lineno} column {e.colno}'
    except RecursionError:
        return None, 'Invalid JSON: nesting is too deep'
    except ValueError as e:
        return None, f'Invalid JSON: {e}'


def _json_rows(obj, nested):
    items = obj if isinstance(obj, list) else [obj]
    rows = [_row_from(item, nested) for item in items]
    columns = []
    seen = set()
    for row in rows:
        for key in row:
            if key not in seen:
                seen.add(key)
                columns.append(key)
    return columns, rows


def _parse_csv(text, delim):
    reader = csv.reader(io.StringIO(text), delimiter=delim, strict=True)
    header = None
    rows = []
    errors = []
    try:
        for rec in reader:
            if not rec:
                continue
            if header is None:
                header = [h.strip() or f'column{i + 1}' for i, h in enumerate(rec)]
                seen = set()
                for h in header:
                    if h in seen and len(errors) < MAX_ERRORS:
                        errors.append(f"duplicate column name '{h}' in header")
                    seen.add(h)
                continue
            if len(rec) != len(header) and len(errors) < MAX_ERRORS:
                errors.append(f'line {reader.line_num} has {len(rec)} fields, expected {len(header)}')
            padded = (rec + [''] * len(header))[:len(header)]
            rows.append(dict(zip(header, padded)))
    except csv.Error as e:
        errors.append(f'CSV syntax error near line {reader.line_num}: {e}')
    if header is None:
        errors.append('CSV has no header row')
        header = []
    return header, rows, errors


def _choice(data, key, default, allowed, label):
    value = data.get(key, default)
    if value is None or value == '':
        value = default
    if not isinstance(value, str) or value not in allowed:
        raise ValueError(f'"{key}" must be one of: {label}')
    return value


def run(data: dict) -> list[dict]:
    if not isinstance(data, dict):
        raise ValueError('input must be an object')
    text = data.get('data')
    if not isinstance(text, str) or not text.strip():
        raise ValueError('"data" must be a non-empty string')
    if len(text) > MAX_CHARS:
        raise ValueError(f'"data" is longer than {MAX_CHARS} characters')
    text = text.lstrip('\ufeff')
    if not text.strip():
        raise ValueError('"data" must be a non-empty string')

    in_fmt = _choice(data, 'inputFormat', 'auto', IN_FORMATS, 'auto, json, csv')
    out_fmt = _choice(data, 'outputFormat', 'csv', OUT_FORMATS, 'csv, json, markdown, validate')
    delim_key = _choice(data, 'delimiter', ',', tuple(DELIMITERS), '",", ";", "tab", "|"')
    delim = DELIMITERS[delim_key]
    nested = data.get('flattenNested', True)
    if nested is None:
        nested = True
    if not isinstance(nested, bool):
        raise ValueError('"flattenNested" must be true or false')

    detected = _detect(text, in_fmt)
    errors = []
    columns, rows = [], []
    if detected == 'json':
        obj, err = _parse_json(text)
        if err:
            errors.append(err)
        else:
            try:
                columns, rows = _json_rows(obj, nested)
            except RecursionError:
                errors.append('Invalid JSON: nesting is too deep to flatten')
    else:
        columns, rows, errors = _parse_csv(text, delim)

    result = {
        'inputFormat': detected,
        'outputFormat': out_fmt,
        'valid': not errors,
        'rowCount': len(rows),
        'columns': columns,
        'error': '; '.join(errors),
        'output': '',
    }

    if out_fmt == 'validate':
        return [result]

    if errors:
        raise ValueError('Cannot convert: ' + '; '.join(errors[:5]) + ' (use outputFormat "validate" to see all problems)')
    if not rows:
        raise ValueError('The data contains no rows to convert')

    try:
        if out_fmt == 'json':
            output = json.dumps(rows, ensure_ascii=False)
        elif out_fmt == 'csv':
            buf = io.StringIO()
            writer = csv.writer(buf, delimiter=delim, lineterminator='\n')
            writer.writerow(columns)
            for row in rows:
                writer.writerow([_cell(row.get(c)) for c in columns])
            output = buf.getvalue().rstrip('\n')
        else:
            def esc(s):
                return s.replace('|', '\\|').replace('\r\n', '<br>').replace('\n', '<br>').replace('\r', '<br>')
            table = [[esc(_cell(row.get(c))) for c in columns] for row in rows]
            output = tabulate(table, headers=[esc(c) for c in columns], tablefmt='github', disable_numparse=True)
    except RecursionError:
        raise ValueError('The data is nested too deeply to convert')
    except csv.Error as e:
        raise ValueError(f'Cannot write CSV: {e}')

    result['output'] = output
    return [result]
