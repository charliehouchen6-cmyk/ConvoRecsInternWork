"""Build a self-contained HTML view from the generated CSV reports."""
import csv
import json
from html import escape
from itertools import groupby

from scoring import METRICS, TARGETS

TARGET_LABELS = {'convorecs': 'ConvoRecs', 'arbiter': 'Arbiter'}
METRIC_LABELS = {'mention': 'Mentions', 'citation': 'Citations', 'official_link': 'Official links'}

PAGE = """<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>ConvoRecs visibility report</title>
<style>
:root { font: 16px/1.5 system-ui, sans-serif; color: #16243b; background: #f4f6fa; }
body { margin: 0; } main { max-width: 1040px; margin: auto; padding: 2rem 1rem; }
h1 { font-size: clamp(1.7rem, 4vw, 2.5rem); margin: 0; }
h2 { margin-top: 0; } a { color: #174aa2; }
nav { display: flex; flex-wrap: wrap; gap: 1rem; }
section { background: white; border: 1px solid #d7dfeb; padding: clamp(1rem, 3vw, 2rem); margin: 1.4rem 0; }
.muted { color: #4d5c73; } .scroll { overflow-x: auto; }
table { border-collapse: collapse; width: 100%; text-align: left; font-variant-numeric: tabular-nums; }
th, td { padding: .55rem .7rem; border-bottom: 1px solid #d7dfeb; vertical-align: top; overflow-wrap: anywhere; }
th { background: #edf2fa; } tbody tr:nth-child(even) { background: #f7f9fc; }
details { border-top: 1px solid #d7dfeb; padding: .65rem 0; }
summary { cursor: pointer; overflow-wrap: anywhere; }
input[type=search] { font: inherit; padding: .4rem; width: min(100%, 25rem); box-sizing: border-box; }
.filters { display: flex; flex-wrap: wrap; gap: .65rem 1rem; align-items: center; }
dl { display: grid; grid-template-columns: minmax(7em, auto) 1fr; gap: .2rem 1rem; }
dt { font-weight: 600; } dd { margin: 0; overflow-wrap: anywhere; white-space: pre-wrap; }
</style>
<main>
<h1>ConvoRecs visibility report</h1>
<nav aria-label="Report sections"><a href="#summary">Summary</a><a href="#runs">Run details</a>
<a href="#deployments">Deployment status</a></nav>
"""

FILTER = """
<script>
const search = document.querySelector('#run-search');
const review = document.querySelector('#review-only');
const status = document.querySelector('#filter-status');
function filterRuns() {
  const query = search.value.trim().toLowerCase();
  let visible = 0;
  for (const run of document.querySelectorAll('#runs details')) {
    run.hidden = (review.checked && run.dataset.review !== 'yes')
      || !run.querySelector('summary').textContent.toLowerCase().includes(query);
    if (!run.hidden) visible++;
  }
  status.textContent = visible + (visible === 1 ? ' run shown' : ' runs shown');
}
search.addEventListener('input', filterRuns);
review.addEventListener('change', filterRuns);
filterRuns();
</script>
"""


def csv_rows(folder, name):
    with (folder / name).open(encoding='utf-8', newline='') as stream:
        yield from csv.DictReader(stream)


def table(out, headings, rows):
    out.write('<div class="scroll"><table><thead><tr>' +
              ''.join(f'<th scope="col">{escape(heading)}</th>' for heading in headings) +
              '</tr></thead><tbody>')
    for row in rows:
        out.write('<tr>' + ''.join(f'<td>{escape(cell)}</td>' for cell in row) + '</tr>')
    out.write('</tbody></table></div>\n')


def rate(value):
    return f'{float(value):.1%}' if value else '—'


def score_cell(row):
    return f"{row['yes']}/{row['scorable']} ({rate(row['rate'])}) · {row['completed_unknown']} unknown"


def visibility_rows(rows):
    fields = ('period', 'scope', 'model', 'target')
    for (period, _, model, target), group in groupby(rows, key=lambda row: tuple(row[k] for k in fields)):
        scores = {row['metric']: score_cell(row) for row in group}
        yield period.title(), model or 'Overall', TARGET_LABELS[target], *(scores[metric] for metric in METRICS)


def comparison_rows(rows):
    for row in rows:
        change = row['change_percentage_points']
        yield (row['model'] or 'Overall', TARGET_LABELS[row['target']], METRIC_LABELS[row['metric']],
               row['eligible_pairs'], rate(row['baseline_rate']), rate(row['rerun_rate']),
               f'{float(change):+.1f} pp' if change else '—',
               row['comparison_timing_status'].replace('_', ' ').capitalize())


def write_run(out, run):
    name = ' · '.join((run['period'].title(), run['model'], run['prompt_id'],
                      f"Round {run['round']}", run['status'].capitalize()))
    if run['needs_review'] == 'yes':
        name += ' · Review needed'
    out.write(f'<details data-review="{escape(run["needs_review"])}"><summary>{escape(name)}</summary><dl>')
    for heading, field in (('Category', 'category'), ('Prompt', 'prompt_text'), ('Run time', 'run_at'),
                           ('Text coverage', 'text_coverage'), ('Link coverage', 'link_coverage'),
                           ('Evidence', 'evidence_ref'), ('Settings', 'settings_notes')):
        if run[field]:
            out.write(f'<dt>{heading}</dt><dd>{escape(run[field])}</dd>')
    out.write('</dl>')
    decisions = []
    for target in TARGETS:
        for metric in METRICS:
            key = f'{target}_{metric}'
            decisions.append((TARGET_LABELS[target], METRIC_LABELS[metric],
                              run[key + '_final'].capitalize() or '—',
                              f"{run[key + '_automatic'].capitalize()} — {run[key + '_reason']}" if run[key + '_automatic'] else '—',
                              run[key + '_override_reason'] or '—'))
    table(out, ('Target', 'Metric', 'Final score', 'Automatic decision', 'Override'), decisions)
    for issue in json.loads(run['review_details_json'] or '[]'):
        out.write(f'<p><b>{escape(issue["code"])}</b> {escape(issue["reason"])}</p>')
    out.write('</details>\n')


def write_html_report(folder):
    """Read the staged CSVs so the displayed scores and exports agree."""
    with (folder / 'report.html').open('w', encoding='utf-8', newline='\n') as out:
        out.write(PAGE)
        out.write('<section id="summary"><h2>Summary</h2>')
        for row in csv_rows(folder, 'results.csv'):
            if row['row_type'] == 'run_count' and row['scope'] == 'total':
                coverage = [f'{row[k]} {k}' for k in ('recorded', 'completed', 'failed', 'unavailable')]
                coverage.extend(f'{row[k]} {k}' for k in ('expected', 'missing') if row[k])
                out.write(f'<p><b>{escape(row["period"].title())}</b> · {escape(" · ".join(coverage))}</p>')
        out.write('<p class="muted">Each cell shows hits / scorable answers, the rate, and how many completed answers still had unknown scores. A dash means there was no scorable answer.</p>')
        results = (row for row in csv_rows(folder, 'results.csv') if row['scope'] in ('total', 'model'))
        for kind, rows in groupby(results, key=lambda row: row['row_type']):
            if kind == 'visibility':
                table(out, ('Period', 'Assistant', 'Target', *(METRIC_LABELS[m] for m in METRICS)), visibility_rows(rows))
            elif kind == 'comparison':
                out.write('<h3>Matched comparisons</h3>')
                table(out, ('Assistant', 'Target', 'Metric', 'Eligible pairs', 'Baseline', 'Rerun', 'Change', 'Timing'), comparison_rows(rows))
        out.write('<p><a href="results.csv">Full results CSV</a></p></section>\n')

        out.write('<section id="runs"><h2>Run details</h2><div class="filters">'
                  '<label>Find a run <input id="run-search" type="search" placeholder="Assistant or prompt ID"></label>'
                  '<label><input id="review-only" type="checkbox"> Needs review</label>'
                  '<span id="filter-status" class="muted" aria-live="polite"></span></div>'
                  '<p class="muted">Select a run to see its coverage, scores, and review reasons.</p>')
        for row in csv_rows(folder, 'run_details.csv'):
            write_run(out, row)
        out.write('<p><a href="run_details.csv">Full run details CSV</a></p></section>\n')

        out.write('<section id="deployments"><h2>Deployment status</h2>')
        rows = csv_rows(folder, 'deployment_status.csv')
        summary = next(rows)
        earliest = summary['earliest_qualifying_rerun_at']
        out.write(f'<p><b>Earliest qualifying rerun</b> · {escape(earliest or "Unconfirmed")}</p>')
        if sum(int(summary[f'{status}_fixes']) for status in ('live', 'pending', 'unknown')):
            table(out, ('Fix', 'Description', 'Affected URL', 'Status', 'Go-live time'),
                  ((row['fix_id'], row['description'], row['affected_url'], row['fix_status'].capitalize(),
                    row['go_live_at'] or '—') for row in rows))
        else:
            rows.close()
            out.write('<p>No website fixes are recorded.</p>')
        out.write('<p><a href="deployment_status.csv">Full deployment status CSV</a></p></section></main>')
        out.write(FILTER + '</html>\n')
