"""Disk-backed group summaries, comparisons, and deployment timing."""
import json
from datetime import datetime, timedelta

from scoring import TARGETS, METRICS


def normalized_prompt(value):
    return value.replace('\r\n', '\n').replace('\r', '\n').strip()


def deployment_summary(db):
    counts = db.execute("SELECT count(*) n, coalesce(sum(status='live'),0) live, coalesce(sum(status='pending'),0) pending, coalesce(sum(status='unknown'),0) unknown, coalesce(sum(status='live' AND length(go_live_at)=10),0) dates, max(CASE WHEN status='live' AND length(go_live_at)>10 THEN go_live_at END) latest FROM fixes").fetchone()
    confirmed = counts['n'] > 0 and counts['live'] == counts['n'] and counts['dates'] == 0
    threshold = ''
    if confirmed:
        threshold = (datetime.fromisoformat(counts['latest'].replace('Z', '+00:00')) + timedelta(days=7)).isoformat(timespec='microseconds').replace('+00:00', 'Z')
    return dict(row_type='summary', live_fixes=counts['live'], pending_fixes=counts['pending'], unknown_fixes=counts['unknown'], date_only_live_fixes=counts['dates'], latest_timestamped_go_live_at=counts['latest'] or '', earliest_qualifying_rerun_at=threshold, timing_status='confirmed_window' if confirmed else 'unconfirmed')


def timing(run_at, threshold):
    if not run_at or not threshold:
        return 'unverified'
    return 'early' if run_at < threshold else 'within_window'


def issue(db, slot, code, reason, target='', metric=''):
    db.execute('INSERT OR IGNORE INTO issues VALUES (?,?,?,?,?)', (slot['id'], code, target, metric, reason))


def slot_scores(db, slot):
    if slot['run_id'] is None:
        return {(t, m): dict(automatic='unknown', final='unknown', reason='Missing planned run.', override_reason='') for t in TARGETS for m in METRICS}
    return {(s['target'], s['metric']): dict(s) for s in db.execute('SELECT * FROM scores WHERE run_id=?', (slot['run_id'],))}


def prepare(db, both, planned, deployment):
    db.execute('''INSERT INTO slots(run_id,period,model,prompt_id,round,category,prompt_text,run_at,status,text_coverage,link_coverage,evidence_ref,settings_notes)
        SELECT id,period,model,prompt_id,round,category,prompt_text,run_at,status,text_coverage,link_coverage,evidence_ref,settings_notes FROM runs''')
    if planned:
        db.execute('''INSERT INTO slots(run_id,period,model,prompt_id,round,category,prompt_text,run_at,status,text_coverage,link_coverage,evidence_ref,settings_notes)
            SELECT NULL,p.period,p.model,p.prompt_id,p.round,p.category,'','','missing','unknown','unknown','','' FROM plans p
            LEFT JOIN runs r USING(period,model,prompt_id,round) WHERE r.id IS NULL''')
    threshold = deployment['earliest_qualifying_rerun_at']
    first_live = db.execute("SELECT min(go_live_at) FROM fixes WHERE status='live'").fetchone()[0]
    for slot in db.execute('SELECT * FROM slots ORDER BY id'):
        if slot['status'] == 'missing':
            issue(db, slot, 'MISSING_RUN', 'Explicitly planned slot has no recorded run.')
        elif slot['status'] != 'completed':
            issue(db, slot, 'RUN_NOT_COMPLETED', f"Run status is {slot['status']}.")
        if not normalized_prompt(slot['prompt_text']):
            issue(db, slot, 'PROMPT_UNVERIFIED', 'Exact submitted prompt is not verified.')
        if not slot['settings_notes']:
            issue(db, slot, 'SETTINGS_UNVERIFIED', 'Collection settings are not recorded; matching conditions cannot be assumed.')
        else:
            issue(db, slot, 'SETTINGS_REVIEW', 'Review recorded settings and any collection deviations: ' + slot['settings_notes'])
        if slot['period'] == 'rerun':
            state = timing(slot['run_at'], threshold)
            db.execute('UPDATE slots SET rerun_timing_status=? WHERE id=?', (state, slot['id']))
            if state != 'within_window':
                issue(db, slot, 'RERUN_TOO_EARLY' if state == 'early' else 'RERUN_TIMING_UNVERIFIED', 'Rerun precedes latest confirmed deployment plus seven days.' if state == 'early' else 'Run time or complete timestamped deployment evidence is missing; comparison is exploratory.')
        elif first_live and slot['run_at'] and slot['run_at'] >= first_live:
            issue(db, slot, 'BASELINE_DEPLOYMENT_OVERLAP', 'Baseline is on/after an in-scope deployment (date-only evidence may mean same-day overlap); pre-deployment baseline is not established.')
        for (target, metric), score in slot_scores(db, slot).items():
            if score['final'] == 'unknown':
                code = 'INCOMPLETE_EVIDENCE'
                if 'AMBIGUOUS_ARBITER' in score['reason']:
                    code = 'AMBIGUOUS_ARBITER'
                elif 'UNCLASSIFIED_LINK' in score['reason']:
                    code = 'UNCLASSIFIED_LINK'
                issue(db, slot, code, score['override_reason'] or score['reason'], target, metric)
    if both:
        prepare_pairs(db, planned)
    db.commit()


def prepare_pairs(db, planned):
    for key in db.execute('SELECT DISTINCT model,prompt_id,round,category FROM slots ORDER BY model,prompt_id,length(round),round'):
        slots = {r['period']: r for r in db.execute('SELECT * FROM slots WHERE model=? AND prompt_id=? AND round=?', (key['model'], key['prompt_id'], key['round']))}
        base, rerun = slots.get('baseline'), slots.get('rerun')
        candidate = int(base is not None and rerun is not None and base['run_id'] is not None and rerun['run_id'] is not None)
        expected = int(planned and base is not None and rerun is not None)
        common = []
        if not candidate:
            for period in ('baseline', 'rerun'):
                other = slots.get(period)
                if other is None:
                    common.append(('UNMATCHED_RUN', f'{period} counterpart is unrecorded and was not explicitly planned.'))
                elif other['status'] == 'missing':
                    common.append(('MISSING_RUN', f'{period} counterpart was explicitly planned but is missing.'))
        for period, slot in slots.items():
            if slot['status'] not in ('completed', 'missing'):
                common.append(('RUN_NOT_COMPLETED', f"{period} counterpart status is {slot['status']}."))
            if not normalized_prompt(slot['prompt_text']):
                common.append(('PROMPT_UNVERIFIED', f'{period} exact prompt is unverified.'))
        if base is not None and rerun is not None:
            bp, rp = normalized_prompt(base['prompt_text']), normalized_prompt(rerun['prompt_text'])
            if bp and rp and bp != rp:
                common.append(('PROMPT_CHANGED', 'Verified baseline and rerun prompt text differ (case-sensitive).'))
            if base['settings_notes'] != rerun['settings_notes']:
                for slot in slots.values():
                    issue(db, slot, 'SETTINGS_CHANGED', 'Recorded collection notes differ across periods; assess comparability manually.')
        decisions = {period: slot_scores(db, slot) for period, slot in slots.items()}
        for target in TARGETS:
            for metric in METRICS:
                reasons = list(common)
                for period in slots:
                    if decisions[period][target, metric]['final'] == 'unknown':
                        reasons.append(('UNSCORABLE_PAIR', f'{period} {target} {metric} is unknown.'))
                eligible = int(candidate and not reasons)
                for slot in slots.values():
                    for code, reason in reasons:
                        issue(db, slot, code, f"Comparison exclusion [{key['model']} / {key['prompt_id']} / round {key['round']}]: {reason}", target, metric)
                db.execute('INSERT INTO pairs VALUES (?,?,?,?,?,?,?,?,?,?,?,?)', (*tuple(key), target, metric, candidate, expected, eligible,
                    int(eligible and decisions['baseline'][target, metric]['final'] == 'yes'),
                    int(eligible and decisions['rerun'][target, metric]['final'] == 'yes'), rerun['rerun_timing_status'] if eligible else ''))


def groups(db, periods):
    yield 'total', '', ''
    marks = ','.join('?' for _ in periods)
    for row in db.execute(f'SELECT DISTINCT model FROM slots WHERE period IN ({marks}) ORDER BY model', periods):
        yield 'model', row['model'], ''
    for row in db.execute(f'SELECT DISTINCT model,category FROM slots WHERE period IN ({marks}) ORDER BY model,category', periods):
        yield 'model_category', row['model'], row['category']


def group_filter(scope, model, category, prefix=''):
    if scope == 'total':
        return '1=1', ()
    if scope == 'model':
        return f'{prefix}model=?', (model,)
    return f'{prefix}model=? AND {prefix}category=?', (model, category)


def counts(db, period, scope, model, category, planned):
    where, args = group_filter(scope, model, category)
    row = db.execute(f"SELECT count(*) slots, coalesce(sum(status!='missing'),0) recorded, coalesce(sum(status='completed'),0) completed, coalesce(sum(status='failed'),0) failed, coalesce(sum(status='unavailable'),0) unavailable FROM slots WHERE period=? AND {where}", (period, *args)).fetchone()
    return {k: row[k] for k in ('recorded', 'completed', 'failed', 'unavailable')} | {'expected': row['slots'] if planned else '', 'missing': row['slots'] - row['recorded'] if planned else ''}


def rate(numerator, denominator):
    return f'{numerator / denominator:.6f}' if denominator else ''


def result_rows(db, periods, planned):
    for row_type in ('run_count', 'visibility'):
        for period in periods:
            for scope, model, category in groups(db, (period,)):
                common = dict(row_type=row_type, period=period, scope=scope, model=model, category=category)
                tally = counts(db, period, scope, model, category, planned)
                if row_type == 'run_count':
                    yield common | tally
                    continue
                where, args = group_filter(scope, model, category, 's.')
                for target in TARGETS:
                    for metric in METRICS:
                        r = db.execute(f"SELECT coalesce(sum(c.final='yes'),0) yes, coalesce(sum(c.final='no'),0) no, coalesce(sum(s.status='completed' AND c.final='unknown'),0) unknown FROM slots s JOIN scores c ON s.run_id=c.run_id WHERE s.period=? AND {where} AND c.target=? AND c.metric=?", (period, *args, target, metric)).fetchone()
                        denominator = r['yes'] + r['no']
                        yield common | tally | dict(target=target, metric=metric, yes=r['yes'], no=r['no'], completed_unknown=r['unknown'], scorable=denominator, rate=rate(r['yes'], denominator))
    if len(periods) == 2:
        for scope, model, category in groups(db, periods):
            where, args = group_filter(scope, model, category)
            for target in TARGETS:
                for metric in METRICS:
                    row = db.execute(f"SELECT coalesce(sum(candidate),0) candidate_pairs, coalesce(sum(expected),0) expected_pairs, coalesce(sum(eligible),0) eligible_pairs, coalesce(sum(baseline_yes),0) baseline_yes, coalesce(sum(rerun_yes),0) rerun_yes, coalesce(sum(eligible AND timing='early'),0) early_pairs, coalesce(sum(eligible AND timing='unverified'),0) unverified_timing_pairs, coalesce(sum(eligible AND timing='within_window'),0) within_window_pairs FROM pairs WHERE {where} AND target=? AND metric=?", (*args, target, metric)).fetchone()
                    r = dict(row)
                    n, b, a = r['eligible_pairs'], r['baseline_yes'], r['rerun_yes']
                    r['expected_pairs'] = r['expected_pairs'] if planned else ''
                    state = 'no_eligible_pairs' if not n else 'exploratory' if r['early_pairs'] or r['unverified_timing_pairs'] else 'confirmed_window'
                    yield dict(row_type='comparison', period='both', scope=scope, model=model, category=category, target=target, metric=metric, **r,
                        baseline_rate=rate(b, n), rerun_rate=rate(a, n), change_percentage_points=f'{100 * (a - b) / n:.6f}' if n else '', comparison_timing_status=state)


def detail_rows(db, periods):
    marks = ','.join('?' for _ in periods)
    for slot in db.execute(f'SELECT * FROM slots WHERE period IN ({marks}) ORDER BY period,model,category,prompt_id,length(round),round', periods):
        row = {k: slot[k] for k in ('period', 'model', 'prompt_id', 'round', 'category', 'prompt_text', 'run_at', 'status', 'text_coverage', 'link_coverage', 'evidence_ref', 'settings_notes', 'rerun_timing_status')}
        issues = [dict(r) for r in db.execute('SELECT code,target,metric,reason FROM issues WHERE slot_id=? ORDER BY code,target,metric,reason', (slot['id'],))]
        row.update(needs_review='yes' if issues else 'no', review_codes='|'.join(sorted({r['code'] for r in issues})), review_details_json=json.dumps(issues, ensure_ascii=False, separators=(',', ':')))
        for (target, metric), score in slot_scores(db, slot).items():
            for field in ('automatic', 'final', 'reason', 'override_reason'):
                row[f'{target}_{metric}_{field}'] = score[field]
        yield row


def deployment_rows(db, summary):
    yield summary
    for fix in db.execute('SELECT * FROM fixes ORDER BY fix_id'):
        row = dict(fix)
        row['fix_status'] = row.pop('status')
        yield dict(row_type='fix', **row)
