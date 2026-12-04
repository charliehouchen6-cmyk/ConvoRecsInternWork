# ConvoRecs AI Visibility Tracker

Use this tracker to measure how often assistants mention ConvoRecs or Arbiter and how often a run documents a link to either official site. The team collects the answers and links. The tracker runs offline, validates the records, scores each target separately, and writes a web report and three CSV exports.

## Run the Week 1 baseline

Open a terminal in the repository’s `convorecs-visibility-tracker` folder. Use Python 3.11 or newer. All dependencies come with Python. Run this command as one line (on Windows, use `py -3` in place of `python3`).

```sh
python3 tracker.py --config panel.json --runs baseline/inputs/runs.csv --links baseline/inputs/links.csv --overrides baseline/inputs/overrides.csv --fixes baseline/inputs/fixes.csv --out reports/reproduced-baseline
```

A successful run prints **72 recorded, 72 completed** and the paths to the reports. The real Week 1 inputs are in [baseline/inputs](baseline/inputs/). The [examples folder](examples/) contains synthetic data and templates for a new study.

## Read the output

Open `report.html` in your browser from the folder named by `--out`. For Week 1, open `reports/reproduced-baseline/report.html`. The summary shows rates and scorable counts by assistant and target. Search by assistant or prompt ID, or select **Needs review** to find flagged runs. Expand a run to see its scores and reasons. The deployment section shows the earliest qualifying rerun when available. The report links to all three CSV exports.

Running the command again refreshes all four files in the output folder.

| File | What to look for |
|---|---|
| `report.html` | Main browser report. Shows rates by assistant and target, searchable run details, deployment status, and links to all three CSV exports. |
| `results.csv` | Filter to `row_type=visibility`, `scope=total`, and `metric=citation` for the headline result. Read `yes`, `scorable`, `rate`, and `completed_unknown` together. Use `scope=model` for individual assistants. |
| `run_details.csv` | One row per run or planned slot. Filter `needs_review=yes` to see the evidence reference, automatic and final scores, reasons, and any overrides. |
| `deployment_status.csv` | Lists the status of recorded fixes and the earliest qualifying rerun time, when known. |

**Rate = yes ÷ (yes + no).** Each completed answer counts at most once per target and metric. Unknowns stay outside the denominator. A blank rate means zero scorable answers. For example, Week 1 had **15 ConvoRecs citations out of 35 scorable responses (42.86%)**. The remaining 37 of 72 were unknown. Arbiter had **3 out of 24 (12.50%)**, with 48 unknown.

## Prepare a new study

Save the first answer to each prompt and its supporting evidence. Copy the [CSV templates](examples/) into a separate study folder and replace the sample rows. Use comma-delimited UTF-8, keep the exact header names, and quote fields containing commas, quotes, or line breaks. A spreadsheet’s CSV export handles quoting.

Each run has a unique combination of **period, model, prompt ID, and round**. Use `baseline` or `rerun`, a consistent assistant label, a stable prompt ID, and a positive whole-number round. Keep one category per prompt ID. Use the same identifiers in every related file.

| Input | What to enter |
|---|---|
| [runs.csv](examples/runs.csv) · required | One row per run. Record the category, exact submitted prompt and timestamp when known, status, answer prose, text and link coverage, evidence reference, and relevant settings. A `completed` run requires an evidence reference. For `failed` or `unavailable`, leave the answer empty, set both coverage fields to `unknown`, and omit related links and overrides. |
| [links.csv](examples/links.csv) | One destination per row, tied to a completed run. Use an absolute HTTP(S) URL without embedded credentials. Label it `source`, `action` (an invitation to visit), or `unclassified` (role unclear). Include external links. Supply this file whenever any run has complete link coverage, even if it contains only the header. |
| [overrides.csv](examples/overrides.csv) · optional | Correct one target and metric on a completed run. Specify `convorecs` or `arbiter`, the metric (`mention`, `citation`, or `official_link`), the final value (`yes`, `no`, or `unknown`), and an evidence-based reason. |
| [fixes.csv](examples/fixes.csv) · optional | One production fix per unique ID, with affected URL, description, and status. A `live` fix needs a go-live date or timestamp and production evidence. For `pending` or `unknown`, leave the date blank. |
| [planned_runs.csv](examples/planned_runs.csv) · optional | List every intended run key and category. Pass it with `--planned-runs` to see missing slots. Without a plan, expected and missing counts stay blank. |

Set `text_coverage` and `link_coverage` independently to `complete`, `partial`, or `unknown`. Complete or partial text needs actual answer prose. A cropped answer can establish a visible hit while leaving absence uncertain. Use timezone-aware timestamps such as `2026-11-27T10:00:00-05:00`. Leave an unverified prompt or time blank.

Run the baseline command above with your study’s input paths and a new output folder. Omit flags for optional files you have not supplied. If validation fails, correct the reported input and run again.

## How scores are decided

- **Mention.** A whole-name match for “ConvoRecs” or “Convo Recs” in answer prose counts regardless of case. URLs alone do not count. For “Arbiter,” check that the passage identifies the ConvoRecs product and record that decision in the overrides file.
- **Citation.** A `source` URL must match the target’s official hostname. **Under version 2, record every written HTTP(S) URL or hyperlink in the matching Google Doc tab as a source**, including lists below the screenshot. A visible citation chip is optional. Supply these URLs in `links.csv` when using the public tracker. The CLI reads prepared CSVs.
- **Official link.** Any recorded link role qualifies on the target’s official hostname. An official `unclassified` link earns a link hit and leaves citation unknown unless an official source is also present.

[panel.json](panel.json) assigns `convorecs.ai` and `www.convorecs.ai` to ConvoRecs and `arbiter.convorecs.ai` to Arbiter. Repeated links count once per target and metric. Complete evidence can establish a negative. Partial evidence with no verified hit leaves the score unknown. The report uses final scores after overrides.

## Compare a rerun

Append `rerun` records using the same assistant, prompt ID, round, and exact submitted prompt. Use `--period both` and read the `comparison` rows in `results.csv`. Each metric compares only pairs with matching verified prompts, completed answers, and scorable results on both sides. The change is in percentage points. Week 1’s exact submitted prompts are unverified, so those rows require prompt verification before a matched comparison.

For a post-fix comparison, record all in-scope deployments. The qualifying window starts seven elapsed days after the latest confirmed go-live timestamp. Pending fixes, missing evidence, or date-only deployment records leave the window unconfirmed.
