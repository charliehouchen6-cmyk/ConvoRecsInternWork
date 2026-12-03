"""Streaming CSV validation, temporary SQLite storage, and staged report I/O."""
import csv
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from readable_report import write_html_report
from scoring import TARGETS, METRICS, score_run

HEADERS = {
    'runs': 'period,model,prompt_id,round,category,prompt_text,run_at,status,answer_text,text_coverage,link_coverage,evidence_ref,settings_notes'.split(','),
    'planned_runs': 'period,model,prompt_id,round,category'.split(','),
    'links': 'period,model,prompt_id,round,url,kind'.split(','),
    'overrides': 'period,model,prompt_id,round,target,metric,value,reason'.split(','),
    'fixes': 'fix_id,affected_url,description,status,go_live_at,evidence_ref'.split(',')}
KEY = ('period', 'model', 'prompt_id', 'round')
RESULT_HEADERS = 'panel_id,rules_version,row_type,period,scope,model,category,target,metric,recorded,completed,failed,unavailable,expected,missing,yes,no,completed_unknown,scorable,rate,candidate_pairs,expected_pairs,eligible_pairs,baseline_yes,rerun_yes,baseline_rate,rerun_rate,change_percentage_points,early_pairs,unverified_timing_pairs,within_window_pairs,comparison_timing_status'.split(',')
DETAIL_HEADERS = 'panel_id,rules_version,period,model,prompt_id,round,category,prompt_text,run_at,status,text_coverage,link_coverage,evidence_ref,settings_notes,rerun_timing_status,needs_review,review_codes,review_details_json'.split(',') + [f'{t}_{m}_{suffix}' for t in TARGETS for m in METRICS for suffix in ('automatic', 'final', 'reason', 'override_reason')]
DEPLOY_HEADERS = 'panel_id,rules_version,row_type,fix_id,affected_url,description,fix_status,go_live_at,evidence_ref,live_fixes,pending_fixes,unknown_fixes,date_only_live_fixes,latest_timestamped_go_live_at,earliest_qualifying_rerun_at,timing_status'.split(',')
CSV_REPORTS = ('results.csv', 'run_details.csv', 'deployment_status.csv')
REPORTS = (*CSV_REPORTS, 'report.html')


class ValidationError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise ValidationError(message)


def timestamp(value):
    require(bool(re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?(?:Z|[+-]\d{2}:\d{2})', value)), 'expected timezone-aware ISO 8601 timestamp')
    try:
        dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
        require(dt.utcoffset() is not None, 'timestamp needs timezone')
        return dt.astimezone(timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z')
    except (ValueError, OverflowError) as exc:
        raise ValidationError(f'invalid timestamp {value!r}: {exc}') from exc


def valid_url(value):
    try:
        u = urlsplit(value)
        require(u.scheme.lower() in ('http', 'https') and bool(u.hostname), 'URL must be absolute HTTP(S) with a hostname')
        require(u.username is None and u.password is None, 'URL credentials are not allowed')
        require(not any(c.isspace() or ord(c) < 32 for c in value), 'URL cannot contain whitespace/control characters')
        require(not any(c in u.hostname for c in '/\\?#'), 'invalid hostname')
        _ = u.port
    except ValueError as exc:
        raise ValidationError(f'invalid URL {value!r}: {exc}') from exc


def load_config(path):
    try:
        with open(path, encoding='utf-8-sig') as stream:
            cfg = json.load(stream)
        require(isinstance(cfg, dict), 'config must be a JSON object')
        for field in ('panel_id', 'rules_version'):
            require(isinstance(cfg.get(field), str) and bool(cfg[field].strip()), f'config {field} must be a nonempty string')
        require(isinstance(cfg.get('official_hosts'), dict) and set(cfg['official_hosts']) == set(TARGETS), 'official_hosts must contain exactly convorecs and arbiter')
        for target in TARGETS:
            hosts = cfg['official_hosts'][target]
            require(isinstance(hosts, list) and bool(hosts), f'{target}: require hostname list')
            for host in hosts:
                require(isinstance(host, str) and bool(re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?\.?', host)), f'invalid configured hostname {host!r}')
        return cfg
    except (ValueError, KeyError, TypeError) as exc:
        raise ValidationError(f'{path}: {exc}') from exc


def csv_rows(path, kind):
    if path is None:
        return
    # Raise the parser's platform-specific field limit, without a dataset cap.
    limit = sys.maxsize
    while True:
        try:
            csv.field_size_limit(limit)
            break
        except OverflowError:
            limit //= 10
    with open(path, encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream, strict=True)
        try:
            require(reader.fieldnames is not None and len(reader.fieldnames) == len(HEADERS[kind]) and set(reader.fieldnames) == set(HEADERS[kind]), f'{path}: header must contain exactly {",".join(HEADERS[kind])}')
            for row in reader:
                loc = f'{path}: row ending at line {reader.line_num}'
                require(None not in row and all(v is not None for v in row.values()), f'{loc}: wrong number of columns')
                for name in row:
                    if name not in ('answer_text', 'prompt_text'):
                        row[name] = row[name].strip()
                yield row, loc
        except (csv.Error, UnicodeError) as exc:
            raise ValidationError(f'{path}: line {reader.line_num}: {exc}') from exc


@contextmanager
def database():
    with tempfile.TemporaryDirectory(prefix='convorecs-db-') as directory:
        db = sqlite3.connect(str(Path(directory) / 'index.sqlite'))
        db.row_factory = sqlite3.Row
        db.executescript('''
            PRAGMA temp_store=FILE;
            PRAGMA cache_size=-4096;
            CREATE TABLE categories(prompt_id TEXT PRIMARY KEY, category TEXT NOT NULL);
            CREATE TABLE runs(id INTEGER PRIMARY KEY, period TEXT, model TEXT, prompt_id TEXT, round TEXT, category TEXT,
                prompt_text TEXT, run_at TEXT, status TEXT, answer_text TEXT, text_coverage TEXT, link_coverage TEXT,
                evidence_ref TEXT, settings_notes TEXT, location TEXT, UNIQUE(period,model,prompt_id,round));
            CREATE TABLE plans(period TEXT, model TEXT, prompt_id TEXT, round TEXT, category TEXT, location TEXT,
                PRIMARY KEY(period,model,prompt_id,round));
            CREATE TABLE links(run_id INTEGER, url TEXT, kind TEXT, UNIQUE(run_id,url,kind));
            CREATE TABLE overrides(run_id INTEGER, target TEXT, metric TEXT, value TEXT, reason TEXT, location TEXT,
                PRIMARY KEY(run_id,target,metric));
            CREATE TABLE fixes(fix_id TEXT PRIMARY KEY, affected_url TEXT, description TEXT, status TEXT, go_live_at TEXT, evidence_ref TEXT);
            CREATE TABLE scores(run_id INTEGER, target TEXT, metric TEXT, automatic TEXT, final TEXT, reason TEXT, override_reason TEXT,
                PRIMARY KEY(run_id,target,metric));
            CREATE TABLE slots(id INTEGER PRIMARY KEY, run_id INTEGER, period TEXT, model TEXT, prompt_id TEXT, round TEXT, category TEXT,
                prompt_text TEXT, run_at TEXT, status TEXT, text_coverage TEXT, link_coverage TEXT, evidence_ref TEXT, settings_notes TEXT,
                rerun_timing_status TEXT DEFAULT '', UNIQUE(period,model,prompt_id,round));
            CREATE TABLE issues(slot_id INTEGER, code TEXT, target TEXT, metric TEXT, reason TEXT,
                UNIQUE(slot_id,code,target,metric,reason));
            CREATE TABLE pairs(model TEXT, prompt_id TEXT, round TEXT, category TEXT, target TEXT, metric TEXT,
                candidate INTEGER, expected INTEGER, eligible INTEGER, baseline_yes INTEGER, rerun_yes INTEGER, timing TEXT);
            CREATE INDEX runs_groups ON runs(period,model,category);
            CREATE INDEX slots_groups ON slots(period,model,category);
            CREATE INDEX pairs_groups ON pairs(model,category,target,metric);
        ''')
        try:
            yield db
        finally:
            db.close()


def validate_key(db, row):
    require(row['period'] in ('baseline', 'rerun'), 'period must be baseline or rerun')
    require(bool(row['model']) and bool(row['prompt_id']), 'model and prompt_id must be nonempty')
    require(bool(re.fullmatch(r'[0-9]+', row['round'])) and bool(row['round'].lstrip('0')), 'round must be a positive integer')
    # Canonical decimal TEXT avoids integer overflow, even for very large rounds.
    row['round'] = row['round'].lstrip('0')
    if 'category' in row:
        require(bool(row['category']), 'category must be nonempty')
        old = db.execute('SELECT category FROM categories WHERE prompt_id=?', (row['prompt_id'],)).fetchone()
        require(old is None or old[0] == row['category'], f"prompt_id {row['prompt_id']!r} has inconsistent category")
        db.execute('INSERT OR IGNORE INTO categories VALUES (?,?)', (row['prompt_id'], row['category']))


def find_run(db, row):
    run = db.execute('SELECT * FROM runs WHERE period=? AND model=? AND prompt_id=? AND round=?', tuple(row[k] for k in KEY)).fetchone()
    require(run is not None, f'orphan row: no run for {tuple(row[k] for k in KEY)!r}')
    require(run['status'] == 'completed', 'links and overrides require a completed run')
    return run


def load_inputs(db, paths, config):
    for kind in HEADERS:
        for row, loc in csv_rows(paths.get(kind), kind):
            try:
                if kind != 'fixes':
                    validate_key(db, row)
                if kind == 'runs':
                    require(row['status'] in ('completed', 'failed', 'unavailable'), 'invalid status')
                    for field in ('text_coverage', 'link_coverage'):
                        require(row[field] in ('complete', 'partial', 'unknown'), f'invalid {field}')
                    if row['run_at']:
                        row['run_at'] = timestamp(row['run_at'])
                    if row['status'] == 'completed':
                        require(bool(row['evidence_ref']), 'completed run needs evidence_ref')
                        require(row['text_coverage'] == 'unknown' or bool(row['answer_text'].strip()), 'complete/partial text coverage requires answer_text')
                    else:
                        require(not row['answer_text'] and row['text_coverage'] == row['link_coverage'] == 'unknown', 'failed/unavailable run must have no answer and unknown coverage')
                    require(paths.get('links') is not None or row['link_coverage'] != 'complete', 'complete link coverage requires --links (header-only is valid for zero links)')
                    db.execute('INSERT INTO runs (' + ','.join(HEADERS[kind]) + ',location) VALUES (' + ','.join('?' for _ in range(14)) + ')', tuple(row[k] for k in HEADERS[kind]) + (loc,))
                elif kind == 'planned_runs':
                    db.execute('INSERT INTO plans VALUES (?,?,?,?,?,?)', tuple(row[k] for k in HEADERS[kind]) + (loc,))
                elif kind == 'links':
                    run = find_run(db, row)
                    valid_url(row['url'])
                    require(row['kind'] in ('source', 'action', 'unclassified'), 'kind must be source, action, or unclassified')
                    db.execute('INSERT OR IGNORE INTO links VALUES (?,?,?)', (run['id'], row['url'], row['kind']))
                elif kind == 'overrides':
                    run = find_run(db, row)
                    require(row['target'] in TARGETS and row['metric'] in METRICS, 'invalid target or metric')
                    require(row['value'] in ('yes', 'no', 'unknown') and bool(row['reason']), 'override needs yes/no/unknown and an evidence-based reason')
                    db.execute('INSERT INTO overrides VALUES (?,?,?,?,?,?)', (run['id'], row['target'], row['metric'], row['value'], row['reason'], loc))
                else:
                    require(bool(row['fix_id']) and bool(row['description']), 'fix_id and description must be nonempty')
                    valid_url(row['affected_url'])
                    require(row['status'] in ('live', 'pending', 'unknown'), 'invalid fix status')
                    if row['status'] == 'live':
                        require(bool(row['go_live_at']) and bool(row['evidence_ref']), 'live fix requires actual go_live_at and production evidence_ref')
                        if re.fullmatch(r'\d{4}-\d{2}-\d{2}', row['go_live_at']):
                            datetime.strptime(row['go_live_at'], '%Y-%m-%d')
                        else:
                            row['go_live_at'] = timestamp(row['go_live_at'])
                    else:
                        require(not row['go_live_at'], 'pending/unknown fix must leave go_live_at blank')
                    db.execute('INSERT INTO fixes VALUES (?,?,?,?,?,?)', tuple(row[k] for k in HEADERS[kind]))
            except (ValueError, sqlite3.IntegrityError, OverflowError) as exc:
                raise ValidationError(f'{loc}: {exc}') from exc
    if paths.get('planned_runs') is not None:
        unplanned = db.execute('SELECT r.* FROM runs r LEFT JOIN plans p USING(period,model,prompt_id,round) WHERE p.period IS NULL LIMIT 1').fetchone()
        require(unplanned is None, f"{unplanned['location'] if unplanned else ''}: recorded run is absent from --planned-runs")
    for run in db.execute('SELECT * FROM runs ORDER BY id'):
        links = db.execute('SELECT url,kind FROM links WHERE run_id=? ORDER BY url,kind', (run['id'],)).fetchall()
        overrides = {(r['target'], r['metric']): r for r in db.execute('SELECT * FROM overrides WHERE run_id=?', (run['id'],))}
        scores = score_run(run, links, overrides, config)
        for target in TARGETS:
            require(scores[target, 'citation']['final'] != 'yes' or scores[target, 'official_link']['final'] == 'yes', f"{run['location']}: inconsistent final scores for {target}: citation yes requires official_link yes; check overrides")
        for (target, metric), decision in scores.items():
            db.execute('INSERT INTO scores VALUES (?,?,?,?,?,?,?)', (run['id'], target, metric, *decision.values()))
    db.commit()


def write_reports(db, config, out, rows):
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    # Stage on the destination filesystem, so each replacement is atomic. Save
    # existing named reports for rollback if a later replacement fails.
    with tempfile.TemporaryDirectory(prefix='.tracker-stage-', dir=out) as temporary:
        stage = Path(temporary)
        for name, headers, iterator in zip(CSV_REPORTS, (RESULT_HEADERS, DETAIL_HEADERS, DEPLOY_HEADERS), rows):
            with (stage / name).open('w', encoding='utf-8', newline='') as stream:
                writer = csv.DictWriter(stream, fieldnames=headers, lineterminator='\n')
                writer.writeheader()
                for row in iterator:
                    writer.writerow({'panel_id': config['panel_id'], 'rules_version': config['rules_version'], **row})
        write_html_report(stage)
        existing = set()
        for name in REPORTS:
            destination = out / name
            require(not destination.is_symlink(), f'refusing to overwrite report symlink: {destination}')
            if destination.exists():
                require(destination.is_file(), f'output report path is not a file: {destination}')
                shutil.copyfile(destination, stage / (name + '.backup'))
                existing.add(name)
        replaced = []
        try:
            for name in REPORTS:
                os.replace(stage / name, out / name)
                replaced.append(name)
        except OSError:
            for name in reversed(replaced):
                if name in existing:
                    os.replace(stage / (name + '.backup'), out / name)
                else:
                    (out / name).unlink()
            raise
    return [out / name for name in REPORTS]
