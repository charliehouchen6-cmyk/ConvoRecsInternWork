"""Behavioral tests: independent expected counts, evidence rules, and safe CLI I/O."""
import contextlib
import csv
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tracker
import tracker_io
from scoring import score_run

ROOT = Path(__file__).resolve().parents[1]
CONFIG = json.loads((ROOT / 'panel.json').read_text())
A = 'Example Provider / Model A v2'


def record(**changes):
    return dict(period='baseline', model='Custom/model-v99', prompt_id='Q1', round='1', category='custom_category', prompt_text='Exact prompt', run_at='', status='completed', answer_text='Nothing named here.', text_coverage='complete', link_coverage='complete', evidence_ref='synthetic://evidence', settings_notes='') | changes


class ScoringTests(unittest.TestCase):
    def scores(self, answer, links=(), overrides=None, **kwargs):
        return score_run(record(answer_text=answer, **kwargs), links, overrides or {}, CONFIG)

    def test_names_boundaries_and_removed_urls(self):
        for answer in ('ConvoRecs', 'CONVO RECS', '[ConvoRecs](https://example.org)'):
            self.assertEqual(self.scores(answer)['convorecs', 'mention']['final'], 'yes')
        for answer in ('xConvoRecs', 'ConvoRecsXYZ', 'convorecs.ai', 'www.convorecs.ai', 'arbiter.convorecs.ai', 'https://example.org/ConvoRecs', '[visit](https://example.org/ConvoRecs)', '[x](ConvoRecs)', '[x](foo(bar(baz(ConvoRecs))))', '[visit][Arbiter]', 'arbiters', 'ArbiterXYZ'):
            s = self.scores(answer)
            self.assertEqual(s['convorecs', 'mention']['final'], 'no', answer)
            self.assertEqual(s['arbiter', 'mention']['final'], 'no', answer)
        self.assertEqual(self.scores('The arbiter decided.')['arbiter', 'mention']['final'], 'unknown')
        self.assertEqual(self.scores('Nothing', prompt_text='ConvoRecs Arbiter')['convorecs', 'mention']['final'], 'no')

    def test_exact_hosts_and_roles(self):
        for url in ('https://convorecs.ai.evil.test/', 'https://evilconvorecs.ai/', 'https://sub.convorecs.ai/', 'https://example.org/convorecs.ai'):
            self.assertEqual(self.scores('Nothing', [dict(url=url,kind='source')])['convorecs','citation']['final'], 'no')
        for kind, citation in (('source', 'yes'), ('action', 'no'), ('unclassified', 'unknown')):
            s = self.scores('Nothing', [dict(url='https://WWW.CONVORECS.AI.:443/path', kind=kind)] * 2)
            self.assertEqual(s['convorecs','official_link']['final'], 'yes')
            self.assertEqual(s['convorecs','citation']['final'], citation)
        s = self.scores('Nothing', [dict(url='https://arbiter.convorecs.ai/',kind='source')])
        self.assertEqual(s['arbiter','citation']['final'], 'yes')
        self.assertEqual(s['convorecs','citation']['final'], 'no')

    def test_partial_positives_and_unknowns(self):
        s = self.scores('Convo Recs', [dict(url='https://convorecs.ai/',kind='source')], text_coverage='partial', link_coverage='partial')
        for metric in ('mention', 'official_link', 'citation'):
            self.assertEqual(s['convorecs',metric]['final'], 'yes')
        self.assertEqual(s['arbiter','mention']['final'], 'unknown')
        self.assertEqual(s['arbiter','citation']['final'], 'unknown')
        s = self.scores('Arbiter', overrides={('arbiter','mention'):dict(value='yes',reason='fixture confirms product')})
        self.assertEqual(s['arbiter','mention']['automatic'], 'unknown')
        self.assertEqual(s['arbiter','mention']['final'], 'yes')


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.dir = Path(self.temp.name)
        for p in (ROOT / 'examples').glob('*.csv'):
            shutil.copyfile(p, self.dir / p.name)
        self.out = self.dir / 'out'

    def read(self, kind, output=False):
        with ((self.out if output else self.dir) / (kind + '.csv')).open(encoding='utf-8-sig', newline='') as f:
            return list(csv.DictReader(f))

    def write(self, kind, rows, headers=None, bom=False):
        with (self.dir / (kind + '.csv')).open('w', encoding='utf-8-sig' if bom else 'utf-8', newline='') as f:
            w = csv.DictWriter(f, fieldnames=headers or tracker_io.HEADERS[kind], lineterminator='\n')
            w.writeheader(); w.writerows(rows)

    def invoke(self, period='both', plan=True, links=True, fixes=True):
        args = ['--config', str(ROOT / 'panel.json'), '--runs', str(self.dir/'runs.csv'), '--overrides', str(self.dir/'overrides.csv'), '--out', str(self.out), '--period', period]
        for enabled, arg, file in ((plan,'planned-runs','planned_runs'), (links,'links','links'), (fixes,'fixes','fixes')):
            if enabled: args += ['--'+arg, str(self.dir/(file+'.csv'))]
        self.stdout, self.stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(self.stdout), contextlib.redirect_stderr(self.stderr):
            return tracker.main(args)

    def select(self, kind='results', **where):
        return [r for r in self.read(kind, True) if all(r[k] == str(v) for k,v in where.items())]

    def snapshot(self):
        return {p.name:p.read_bytes() for p in self.out.iterdir() if p.name in tracker_io.REPORTS}

    def test_example_hand_counts_and_determinism(self):
        self.assertEqual(self.invoke(),0,self.stderr.getvalue())
        self.assertEqual(set(self.snapshot()),set(tracker_io.REPORTS))
        b = self.select(row_type='run_count',period='baseline',scope='total')[0]
        self.assertEqual([b[k] for k in ('recorded','completed','failed','expected','missing')],['5','4','1','5','0'])
        r = self.select(row_type='run_count',period='rerun',scope='total')[0]
        self.assertEqual([r[k] for k in ('recorded','expected','missing')],['5','6','1'])
        s = self.select(row_type='visibility',period='baseline',scope='total',target='convorecs',metric='citation')[0]
        self.assertEqual([s[k] for k in ('yes','no','completed_unknown','scorable','rate')],['1','2','1','3','0.333333'])
        s = self.select(row_type='comparison',scope='total',target='convorecs',metric='citation')[0]
        self.assertEqual([s[k] for k in ('candidate_pairs','expected_pairs','eligible_pairs','baseline_yes','rerun_yes','change_percentage_points','early_pairs','unverified_timing_pairs','within_window_pairs','comparison_timing_status')],['4','4','3','1','2','33.333333','1','1','1','exploratory'])
        s = self.select(row_type='run_count',period='rerun',scope='model',model='Example Planned Only')[0]
        self.assertEqual([s[k] for k in ('recorded','expected','missing')], ['0','1','1'])
        original=self.snapshot();(self.out/'keep.txt').write_text('untouched')
        self.assertEqual(self.invoke(),0);self.assertEqual(self.snapshot(),original)
        self.assertEqual((self.out/'keep.txt').read_text(),'untouched')

    def test_readable_report_displays_scores_and_escapes_input(self):
        self.write('runs', [record(model='<sample>', answer_text='ConvoRecs')])
        self.write('links', [])
        self.write('overrides', [])
        self.assertEqual(self.invoke(period='baseline', plan=False, fixes=False), 0, self.stderr.getvalue())
        report = (self.out / 'report.html').read_text(encoding='utf-8')
        self.assertIn('1/1 (100.0%) · 0 unknown', report)
        self.assertIn('&lt;sample&gt;', report)
        self.assertNotIn('<sample>', report)
        self.assertIn('Earliest qualifying rerun</b> · Unconfirmed', report)

    def test_observed_only_baseline_and_empty_period(self):
        self.assertEqual(self.invoke(period='baseline',plan=False,fixes=False),0)
        for row in self.read('results',True):
            self.assertNotEqual(row['row_type'],'comparison')
            self.assertEqual(row['expected'],'');self.assertEqual(row['missing'],'')
        self.write('runs',[]);self.write('links',[]);self.write('overrides',[])
        self.assertEqual(self.invoke(period='rerun',plan=False),0)
        self.assertEqual(len(self.read('results',True)),7)
        self.assertEqual(self.select(row_type='run_count')[0]['recorded'],'0')
        for r in self.select(row_type='visibility'): self.assertEqual(r['rate'],'')

    def test_details_keep_all_issues_and_override_trail(self):
        self.assertEqual(self.invoke(),0)
        r = self.select('run_details',period='baseline',model=A,prompt_id='P1',round=1)[0]
        self.assertEqual(r['arbiter_mention_automatic'],'unknown');self.assertEqual(r['arbiter_mention_final'],'yes')
        self.assertNotIn('AMBIGUOUS_ARBITER',r['review_codes']);self.assertTrue(r['arbiter_mention_override_reason'])
        r = self.select('run_details',model='Example Sparse C')[0]
        for code in ('PROMPT_UNVERIFIED','UNMATCHED_RUN','INCOMPLETE_EVIDENCE'): self.assertIn(code,r['review_codes'])
        issues=json.loads(r['review_details_json'])
        self.assertTrue(all(set(x)=={'code','target','metric','reason'} for x in issues))
        r = self.select('run_details',model='Example Planned Only')[0]
        self.assertEqual(r['status'],'missing');self.assertEqual(r['convorecs_citation_final'],'unknown')
        self.assertIn('MISSING_RUN',r['review_codes'])
        r = self.select('run_details',period='rerun',model=A,prompt_id='P2')[0]
        self.assertIn('PROMPT_CHANGED',r['review_codes'])

    def test_deployment_boundary_pending_date_only_and_missing(self):
        self.assertEqual(self.invoke(),0)
        dep=self.read('deployment_status',True)
        self.assertEqual(len(dep),3)
        self.assertEqual(dep[0]['earliest_qualifying_rerun_at'],'2026-11-27T15:00:00.000000Z')
        self.assertEqual(dep[1]['evidence_ref'],'synthetic://deployment/1')
        self.assertEqual(self.select('run_details',period='rerun',model=A,prompt_id='P1',round=1)[0]['rerun_timing_status'],'within_window')
        self.assertEqual(self.select('run_details',period='rerun',model=A,prompt_id='P1',round=7)[0]['rerun_timing_status'],'early')
        original=self.read('fixes')
        for status,date in [('pending',''),('unknown',''),('live','2026-11-20')]:
            data=[dict(x) for x in original];data[1].update(status=status,go_live_at=date);self.write('fixes',data)
            self.assertEqual(self.invoke(),0)
            self.assertEqual(self.read('deployment_status',True)[0]['timing_status'],'unconfirmed')
            self.assertEqual(self.select('run_details',period='rerun',model=A,prompt_id='P1',round=7)[0]['rerun_timing_status'],'unverified')
        self.write('fixes',[]);self.assertEqual(self.invoke(),0)
        self.assertEqual(self.read('deployment_status',True)[0]['live_fixes'],'0')

    def test_invalid_inputs_preserve_reports(self):
        self.assertEqual(self.invoke(),0); original=self.snapshot()
        sources={k:self.read(k) for k in tracker_io.HEADERS}
        mutations=[
            ('runs',lambda r:r.append(r[0].copy())),
            ('runs',lambda r:r[0].update(run_at='2026-01-01T12:00:00')),
            ('runs',lambda r:r[0].update(run_at='2026-02-30T12:00:00Z')),
            ('runs',lambda r:r[0].update(round='0')),
            ('runs',lambda r:r[0].update(status='bad')),
            ('runs',lambda r:r[0].update(evidence_ref='')),
            ('runs',lambda r:r[0].update(answer_text='')),
            ('runs',lambda r:r[0].update(status='failed')),
            ('runs',lambda r:r[-1].update(category='conflicting',prompt_id='P1')),
            ('links',lambda r:r[0].update(model='orphan')),
            ('links',lambda r:r[0].update(url='https://u:p@convorecs.ai')),
            ('links',lambda r:r[0].update(url='javascript:alert(1)')),
            ('links',lambda r:r[0].update(url='https://convorecs.ai:bad')),
            ('links',lambda r:r[0].update(kind='bad')),
            ('overrides',lambda r:r[0].update(model='orphan')),
            ('overrides',lambda r:r.append(r[0].copy())),
            ('overrides',lambda r:r[0].update(reason='')),
            ('overrides',lambda r:r[0].update(target='convorecs',metric='official_link',value='no')),
            ('planned_runs',lambda r:r.pop(0)),
            ('planned_runs',lambda r:r.append(r[0].copy())),
            ('fixes',lambda r:r[0].update(go_live_at='')),
            ('fixes',lambda r:r[0].update(status='pending')),
            ('fixes',lambda r:r[0].update(evidence_ref='')),
        ]
        for kind, mutate in mutations:
            with self.subTest(kind=kind,mutation=mutate):
                for k,data in sources.items():self.write(k,data)
                rows=[dict(x) for x in sources[kind]];mutate(rows);self.write(kind,rows)
                self.assertEqual(self.invoke(),1,self.stderr.getvalue());self.assertEqual(self.snapshot(),original)
                self.assertIn('.csv',self.stderr.getvalue())
        for k,data in sources.items():self.write(k,data)
        self.assertEqual(self.invoke(links=False),1);self.assertEqual(self.snapshot(),original)
        (self.dir/'runs.csv').write_text('wrong,header\n')
        self.assertEqual(self.invoke(),1);self.assertEqual(self.snapshot(),original)

    def test_validate_unselected_period_and_malformed_csv(self):
        rows=self.read('runs');rows[-1]['run_at']='invalid';self.write('runs',rows)
        self.assertEqual(self.invoke(period='baseline'),1)
        (self.dir/'runs.csv').write_text(','.join(tracker_io.HEADERS['runs'])+'\n"unterminated')
        self.assertEqual(self.invoke(),1)

    def test_bom_header_order_multiline_and_large_sparse_dataset(self):
        rows=[]
        for model_index in range(29):
            for n in range(1,model_index%8+2):
                rows.append(record(model=f'Provider {model_index:02}, model/β',prompt_id=f'P{n}',round=str(n*13),category=f'C{n%5}',prompt_text='A prompt, with\r\nnewlines',answer_text='ConvoRecs,\nvisible.'))
        self.assertGreater(len(rows),72)
        self.write('runs',rows,list(reversed(tracker_io.HEADERS['runs'])),bom=True)
        self.write('links',[]);self.write('overrides',[])
        self.assertEqual(self.invoke(period='baseline',plan=False),0,self.stderr.getvalue())
        total=int(self.select(row_type='run_count',scope='total')[0]['recorded'])
        self.assertEqual(total,len(rows))
        for scope in ('model','model_category'):
            self.assertEqual(sum(int(r['recorded']) for r in self.select(row_type='run_count',scope=scope)),total)
        s=self.select(row_type='visibility',scope='total',target='convorecs',metric='mention')[0]
        self.assertEqual(s['yes'],str(total));self.assertEqual(s['rate'],'1.000000')
        before=self.snapshot();self.write('runs',list(reversed(rows)))
        self.assertEqual(self.invoke(period='baseline',plan=False),0);self.assertEqual(before,self.snapshot())

    def test_prompt_normalization_metric_specific_pairing_and_huge_round(self):
        huge='9'*5000
        rows=[record(round=huge,prompt_text=' Exact\r\nprompt ',answer_text='Arbiter'),record(period='rerun',round=huge,prompt_text='Exact\nprompt',answer_text='No names')]
        self.write('runs',rows);self.write('links',[]);self.write('overrides',[])
        self.assertEqual(self.invoke(plan=False),0,self.stderr.getvalue())
        self.assertEqual(self.select(row_type='comparison',scope='total',target='convorecs',metric='citation')[0]['eligible_pairs'],'1')
        self.assertEqual(self.select(row_type='comparison',scope='total',target='arbiter',metric='mention')[0]['eligible_pairs'],'0')
        rows[-1]['prompt_text']='exact\nprompt';self.write('runs',rows)
        self.assertEqual(self.invoke(plan=False),0)
        self.assertEqual(self.select(row_type='comparison',scope='total',target='convorecs',metric='citation')[0]['eligible_pairs'],'0')

    def test_no_links_unknown_and_header_only_zero_links(self):
        self.write('runs',[record(link_coverage='unknown',text_coverage='unknown',answer_text='')]);self.write('overrides',[])
        self.assertEqual(self.invoke(plan=False,links=False),0)
        r=self.select(row_type='visibility',scope='total',period='baseline',target='convorecs',metric='citation')[0]
        self.assertEqual(r['rate'],'');self.assertEqual(r['completed_unknown'],'1')
        self.write('runs',[record()]);self.write('links',[])
        self.assertEqual(self.invoke(plan=False),0)
        r=self.select(row_type='visibility',scope='total',period='baseline',target='convorecs',metric='citation')[0]
        self.assertEqual(r['no'],'1');self.assertEqual(r['rate'],'0.000000')

    def test_publication_failure_rolls_back(self):
        self.assertEqual(self.invoke(),0);before=self.snapshot()
        original=tracker_io.os.replace;count=0
        def replace(src,dst):
            nonlocal count
            count+=1
            if count==len(tracker_io.REPORTS):raise OSError('synthetic publication failure')
            return original(src,dst)
        with patch('tracker_io.os.replace',side_effect=replace):
            self.assertEqual(self.invoke(),1)
        self.assertEqual(self.snapshot(),before)


    def test_missing_counterpart_expected_pairs_and_status_counts(self):
        rows=[record(prompt_id='Q1',status='failed',answer_text='',text_coverage='unknown',link_coverage='unknown'),record(prompt_id='Q2',status='unavailable',answer_text='',text_coverage='unknown',link_coverage='unknown'),record(period='rerun',prompt_id='Q3')]
        plans=[{k:r[k] for k in tracker_io.HEADERS['planned_runs']} for r in rows]
        plans.append(dict(period='rerun',model=rows[0]['model'],prompt_id='Q1',round='1',category='custom_category'))
        self.write('runs',rows);self.write('planned_runs',plans);self.write('links',[]);self.write('overrides',[])
        self.assertEqual(self.invoke(),0,self.stderr.getvalue())
        count=self.select(row_type='run_count',scope='total',period='baseline')[0]
        self.assertEqual((count['recorded'],count['failed'],count['unavailable']),('2','1','1'))
        pair=self.select(row_type='comparison',scope='total',target='convorecs',metric='citation')[0]
        self.assertEqual((pair['candidate_pairs'],pair['expected_pairs'],pair['eligible_pairs']),('0','1','0'))
        self.assertEqual(pair['comparison_timing_status'],'no_eligible_pairs')
        q1=self.select('run_details',period='baseline',prompt_id='Q1')[0]
        self.assertIn('MISSING_RUN',q1['review_codes'])
        q3=self.select('run_details',period='rerun',prompt_id='Q3')[0]
        self.assertIn('UNMATCHED_RUN',q3['review_codes']);self.assertNotIn('MISSING_RUN',q3['review_codes'])

    def test_whole_file_validation_and_input_hashes(self):
        import hashlib
        before={f.name:hashlib.sha256(f.read_bytes()).hexdigest() for f in self.dir.glob('*.csv')}
        self.assertEqual(self.invoke(),0)
        after={f.name:hashlib.sha256(f.read_bytes()).hexdigest() for f in self.dir.glob('*.csv')}
        self.assertEqual(before,after)
        links=self.read('links');links[0].update(model='Example Model B',prompt_id='P4',round='9');self.write('links',links)
        self.assertEqual(self.invoke(),1);self.assertIn('completed run',self.stderr.getvalue())

    def test_baseline_overlap_and_exact_boundary_across_timezones(self):
        rows=[record(run_at='2026-11-20T11:00:00-05:00'),record(period='rerun',run_at='2026-11-27T10:00:00-05:00')]
        self.write('runs',rows);self.write('links',[]);self.write('overrides',[])
        self.assertEqual(self.invoke(plan=False),0)
        base=self.select('run_details',period='baseline')[0];rerun=self.select('run_details',period='rerun')[0]
        self.assertIn('BASELINE_DEPLOYMENT_OVERLAP',base['review_codes'])
        self.assertEqual(rerun['rerun_timing_status'],'within_window')
        pair=self.select(row_type='comparison',scope='total',target='convorecs',metric='citation')[0]
        self.assertEqual(pair['comparison_timing_status'],'confirmed_window')

    def test_file_and_generation_failures_keep_existing_outputs(self):
        self.assertEqual(self.invoke(),0);before=self.snapshot()
        with patch('reporting.detail_rows',side_effect=OSError('synthetic generation failure')):
            self.assertEqual(self.invoke(),1)
        self.assertEqual(before,self.snapshot())
        (self.dir/'runs.csv').unlink()
        self.assertEqual(self.invoke(),1);self.assertEqual(before,self.snapshot())


if __name__=='__main__': unittest.main()
