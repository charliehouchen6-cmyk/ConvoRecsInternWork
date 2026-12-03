# ConvoRecs AI Visibility Tracker

Measure how often a first-turn assistant answer cites an official site, mentions ConvoRecs or Arbiter, or links to either target. Each answer contributes at most one hit per target and metric. Start with the citation rate in `results.csv` and read its denominator alongside it.

[User guide](USER_GUIDE.md)

## Run it locally

Use Python 3.11 or newer with the standard library. From the directory containing `tracker.py`, run the synthetic example and tests. On Windows substitute `py -3` for `python3`, or use `python` if it points to a supported version.

```sh
python3 tracker.py --config panel.json --runs examples/runs.csv --links examples/links.csv --overrides examples/overrides.csv --fixes examples/fixes.csv --planned-runs examples/planned_runs.csv --period both --out reports/example
python3 -m unittest discover -s tests -v
```

To see the same observed responses without a collection plan, run:

```sh
python3 tracker.py --config panel.json --runs examples/runs.csv --links examples/links.csv --overrides examples/overrides.csv --fixes examples/fixes.csv --period both --out reports/example-observed
```

To reproduce the real Week 1 baseline from a fresh clone, run:

```sh
python3 tracker.py --config panel.json --runs baseline/inputs/runs.csv --links baseline/inputs/links.csv --overrides baseline/inputs/overrides.csv --fixes baseline/inputs/fixes.csv --out reports/reproduced-baseline
```

The prepared inputs are in `baseline/inputs/`. The checked-in snapshots are [results.csv](baseline/reports/results.csv) and [run_details.csv](baseline/reports/run_details.csv). Private evidence references were replaced by run IDs in the shared inputs.

The default period is `baseline`. Select `rerun` for rerun summaries alone or `both` for summaries plus comparisons. Every command validates all supplied rows, including unselected periods. Success prints coverage and the report and CSV paths. A validation or I/O error exits nonzero.

## Read the reports

Open `report.html` in the output folder for the readable summary, searchable run details, and deployment status. Links in the report open the full CSV exports.

Import the CSVs as UTF-8 into Excel or Google Sheets. Preserve identifiers such as prompt IDs as text. Apply a filter to the header row.

| File | How to use it |
|---|---|
| `results.csv` | Filter `row_type=visibility`, `scope=total`, `metric=citation`. Read `yes`, `scorable` and `completed_unknown` for each target. Select `model` or `model_category` to inspect a subgroup. Use `run_count` for collection coverage and `comparison` for matched changes. |
| `run_details.csv` | Filter `needs_review=yes`, then narrow `review_codes` to an issue such as `AMBIGUOUS_ARBITER` or `PROMPT_CHANGED`. Use the model, prompt ID, round and evidence reference to retrieve the original. Each metric retains its automatic score, reason, final score and override reason. `review_details_json` gives every issue and the affected target/metric. |
| `deployment_status.csv` | The first row summarizes live, pending, unknown and date-only fixes. Read the earliest qualifying time there, then use the individual fix rows to check the production evidence. |

Visibility rates pool counts across runs. The denominator is `yes + no`, and the rate is `yes / scorable`, rounded to six decimal places. An empty rate means there were zero scorable runs. A zero rate means at least one run was scorable and none was positive. Failed, unavailable and missing runs have separate coverage counts. Only completed runs can contribute to `completed_unknown`. Select one scope at a time to avoid counting the same runs at multiple levels.

## Prepare a response log

Use comma-delimited UTF-8 CSV. A UTF-8 BOM, reordered columns, and quoted commas or newlines are supported. Use exactly the named headers. The five example files provide templates.

| File | Header | When to supply it |
|---|---|---|
| `runs.csv` | `period,model,prompt_id,round,category,prompt_text,run_at,status,answer_text,text_coverage,link_coverage,evidence_ref,settings_notes` | Required. One selected observation per run key. |
| `links.csv` | `period,model,prompt_id,round,url,kind` | Required whenever any row claims complete link coverage. Pass just the header if inspection found zero links everywhere. |
| `overrides.csv` | `period,model,prompt_id,round,target,metric,value,reason` | Optional. One reasoned correction to one metric for one target in a completed run. |
| `fixes.csv` | `fix_id,affected_url,description,status,go_live_at,evidence_ref` | Optional. Include all production fixes in scope for a timing comparison. |
| `planned_runs.csv` | `period,model,prompt_id,round,category` | Optional. A checklist with one intended slot per row. |

**Identify the run.** The key is `period,model,prompt_id,round`. Period is `baseline` or `rerun`. A model, prompt ID or category can be any nonempty, case-sensitive label. To add another model, add its rows using a consistent label such as the provider, model and version. Keep one category per prompt ID across files and periods. Use positive whole-number rounds. Gaps are valid and leading zeroes identify the same round. Retain retry history with the evidence and choose one observation for each key.

**Capture the first turn.** Record the exact submitted prompt and execution time only when verified. Use timezone-aware timestamps such as `2026-11-27T10:00:00-05:00`. Record model/mode, search mode, account tier, new-chat status, memory or personalization, and deviations in `settings_notes`. A delivered answer, including a request for a résumé, is `completed` and needs an `evidence_ref`. A `failed` or `unavailable` run has an empty answer, unknown text and link coverage, and no links or overrides.

**Assess the evidence.** Use `complete`, `partial` or `unknown` independently for text and links. Transcribe verified answer prose into `answer_text`. Keep prompts, editorial summaries, follow-up responses and source-panel labels out of the body. Complete or partial text coverage requires some answer text. Inspect first-turn links and source panels separately. Keep hidden or unresolved destinations in the evidence notes and mark the coverage gap. A cropped capture may establish a positive while leaving absence uncertain.

**Record links.** Use absolute HTTP(S) destination URLs with a hostname and no credentials. Record inline citations and original-panel sources as `source`, invitations to visit a site as `action`, and verified destinations with unclear roles as `unclassified`. Retain external destinations. A URL can occur in both roles. Repeated identical rows count once. The tracker works offline and uses the recorded destination directly.

**Opt into planned coverage.** Supply `--planned-runs` when the intended slots are known. Every recorded key must appear in the plan. A planned slot without a record appears as `missing`, even for a model with zero observations. Each period has its own expected count. Without a plan, expected and missing fields stay blank.

## Apply the scoring rules

| Metric | What earns a yes | When a decision needs more evidence |
|---|---|---|
| Official-site citation | A verified `source` URL has an exact official hostname for the target. | An official unclassified link or incomplete inspection leaves citation unknown unless an official source is already verified. Complete inspection with only action or external links yields no. |
| Mention | The answer prose contains the whole name ConvoRecs or Convo Recs, case-insensitively. Arbiter requires confirmation that the word refers to the product. | A whole-word Arbiter match starts as unknown. With no match, complete prose supports no and other coverage yields unknown. URL text, bare official hosts and Markdown destinations are removed before matching. Displayed link labels remain. |
| Official link | Any verified link kind has an exact official hostname for the target. | Complete inspection with no match yields no. Incomplete inspection without a verified match yields unknown. |

`panel.json` assigns `convorecs.ai` and `www.convorecs.ai` to ConvoRecs and `arbiter.convorecs.ai` to Arbiter. Host matching ignores case and one trailing DNS dot. Lookalike hosts and other subdomains do not qualify. Keep the configuration with each study. If scoring or the host list changes, version the rules and rescore both periods consistently.

For an Arbiter candidate, open the evidence reference. If the context identifies the product, add an override for that key with `target=arbiter`, `metric=mention`, `value=yes` and a reason identifying the passage and capture. If the word refers to a legal arbiter, use `no` only after checking the whole answer for a product mention. Otherwise retain `unknown`. Correct transcription errors in the input first. The allowed override values are `yes`, `no` and `unknown`. A final citation yes requires a final official-link yes for the same target.

## Add a rerun and interpret change

1. Record each in-scope fix with a unique ID, affected URL, description and status (`live`, `pending` or `unknown`). A live fix requires evidence of deployment to production and the actual timestamp or verified calendar date. Pending and unknown fixes leave the date blank. A merge or approval alone cannot verify production timing.
2. Once every in-scope fix is live with a timestamp, add seven elapsed days to the latest deployment. A run exactly at that threshold qualifies. With an empty log, a pending or unknown fix, or any date-only live entry, the window stays unconfirmed.
3. Repeat the exact verified prompt panel with the same model labels, prompt IDs and rounds. Start a fresh conversation, turn memory off where available, record settings and save first-turn evidence. Append the rows as `rerun` and run with `--period both`. Add intended slots for both periods if using a plan.
4. In `results.csv`, compare the two rates on the same eligible pairs. A candidate has a record on both sides. Expected pairs are the intersection of explicitly planned keys. A pair qualifies for a given target and metric only if both answers completed, both exact prompts are verified and match, and both final scores are yes or no. Prompt comparison is case-sensitive after outer trimming and line-ending normalization. Reasons for exclusions appear on individual run rows.

The change in percentage points is 100 times the difference between matched rates. `no_eligible_pairs` leaves both rates and change blank. Any eligible early or unknown-time rerun makes that comparison `exploratory`. `confirmed_window` means all eligible reruns meet the time threshold. A known early run remains flagged even when another run lacks a timestamp.

Review settings manually. Blank notes get `SETTINGS_UNVERIFIED`, populated notes get `SETTINGS_REVIEW`, and differences get `SETTINGS_CHANGED`. These flags preserve context for interpreting eligible pairs. A baseline timestamp overlapping an in-scope deployment also gets a review flag. Unknown collection times leave pre-deployment status unresolved. These rates describe the collected panel. They cannot establish the effect of a fix on traffic or the broader market.

## Check the synthetic example by hand

The baseline records five runs. Four completed and one failed. For ConvoRecs citation, one completed answer has an official source, two have complete inspections without one, and one is unknown. The rate is 1 / (1 + 2) = 0.333333. The rerun records five completed runs. With the plan, the expected counts are five baseline and six rerun, giving zero and one missing respectively. Without the plan, the recorded totals stay five and five, and both expected and missing stay blank.

Four keys have records in both periods. Three qualify for ConvoRecs citation. Their hits change from one to two, giving 1/3 versus 2/3 and a gain of 33.333333 percentage points. The two synthetic fixes set a window starting November 27, 2026 at 15:00 UTC. Of those three eligible reruns, one was early, one has an unknown run time, and one met the window. The comparison is exploratory.

## Internship workbook and real baseline

The source workbook is `Week 1 Log.xlsx`. Use the ChatGPT, Perplexity, Gemini and Copilot tabs for observations. The AEO SEO Brief provides historical context. Each model tab has six question rows in column A, three candidate run cells per row in B–D, source documents in E and review context in F–G.

| Workbook rows | Prompt IDs in row order | Category |
|---|---|---|
| 3, 4 | C1, C2 | company_recognition |
| 6, 7 | A1, A2 | career_fit |
| 9, 10 | T1, T2 | tool_discovery |

For each populated cell, use the tab as model and B, C or D as round 1, 2 or 3. Preserve the workbook cell, question label, summary and source locator in the private provenance file. Open the matching original capture to score the response. Future workbooks can use a different layout if they map to the same CSV headers.

Under baseline rules version 2, each written HTTP(S) URL or hyperlink in the matching saved document tab counts as a `source` for that run. This includes link lists and follow-up text below a screenshot. A URL or source chip in the screenshot is optional. These citation scores measure sources documented for the run. Link coverage can remain partial when the evidence does not establish absence.

The private historical preparation script, `python3 data/prepare_baseline.py`, extracts and deduplicates written URLs and hyperlink destinations per run. It writes the counted URLs and their tab references to `data/provenance.csv` and records the URLs as sources in `data/links.csv`. Use it to rebuild the private working inputs from the original evidence. The checked-in inputs can be scored directly. The script preserves an existing fix log.

All 72 cells represent completed runs, 18 per model. Original screenshots were available for 64 runs across 23 linked documents. Eight ChatGPT runs had summaries only. In the private CSV, the 64 screenshot-backed runs use verified opening excerpts with partial text coverage. The 98 documented mention overrides record product identification or absence established from the underlying capture. The following totals use the final scores.

| Target and metric | Yes | No | Completed unknown | Scorable | Rate |
|---|---:|---:|---:|---:|---:|
| ConvoRecs citation | 15 | 20 | 37 | 35 | 0.428571 |
| Arbiter citation | 3 | 21 | 48 | 24 | 0.125000 |
| ConvoRecs mention | 20 | 39 | 13 | 59 | 0.338983 |
| Arbiter mention | 17 | 42 | 13 | 59 | 0.288136 |
| ConvoRecs official link | 15 | 20 | 37 | 35 | 0.428571 |
| Arbiter official link | 3 | 21 | 48 | 24 | 0.125000 |

The preparation found 166 distinct run-and-source-URL records across 40 saved document tabs, alongside 18 visible external action links. For example, the Gemini C2 round 2 and Perplexity C1 round 1 tabs both list the ConvoRecs and Arbiter websites. Each earns one citation and one official-link hit per target under rules version 2. Citation and official-link coverage remains unknown for 37 ConvoRecs scores and 48 Arbiter scores.

Of the previously flagged cells, ChatGPT A1 round 1 still lacks an original, Gemini A1 round 2 lacks a verified ending, Gemini C1 round 2 supports positive mentions despite its uncertain ending, and Copilot T2 round 3 has obscured content. Perplexity T1 round 1 and T2 rounds 1 and 3 also have obscured passages. Preserve known personalization and wording variations in the notes and provenance. Exact prompt submissions and run timestamps remain unverified throughout. Recover verified prompt wording before using these historical rows in a matched comparison. Production deployment evidence is outstanding, so the real fix log is header-only and the earliest rerun time is unknown.

## Project files and operating limits

`tracker.py` provides the CLI, `tracker_io.py` validates files and publishes reports, `scoring.py` evaluates individual runs, and `reporting.py` computes coverage, comparisons and timing. `panel.json` holds study metadata. The five CSVs in `examples/` contain synthetic data. `tests/test_tracker.py` covers scoring, validation, arbitrary labels, sparse and large panels, report reproducibility, timing boundaries and publication failures.

Keep original answers, screenshots, source URLs, real working CSVs, overrides and deployment evidence in private storage. The local `data/provenance.csv` connects the working rows to their sources. The project's `.gitignore` excludes the private `data/` directory, generated `reports/`, Python caches and virtual environments. The shared inputs and report snapshots are tracked separately under `baseline/`. Run details and reports can contain private source references.

The tracker streams CSVs and keeps its indexes, joins and aggregates in temporary SQLite files. Budget disk space for the inputs, indexes, staged outputs and copies of prior reports. Runtime grows with observations, links, groups and comparison issues. The largest individual field and the evidence for one run must fit in memory and within the platform's CSV/SQLite limits. There is no configured dataset row or byte cap. Use extended timezone-aware timestamps with a T separator, minutes, optional seconds and up to six fractional digits, ending in Z or a signed HH:MM offset. Output timestamps use UTC microseconds. A fix date alone retains day precision.

Use a dedicated output directory and one writer at a time. Successful runs replace the HTML report and three CSV exports. Validation and generation finish before publication, and caught replacement errors trigger rollback. A power loss during the four separate replacements can leave a mixed set. Re-running the same command regenerates the reports deterministically. Verification was performed locally on macOS.
