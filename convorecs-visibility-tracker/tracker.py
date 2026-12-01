#!/usr/bin/env python3
"""ConvoRecs first-turn AI visibility tracker (Python 3.11+, standard library)."""
import argparse
import sqlite3
import sys
from pathlib import Path

import reporting
import tracker_io as io


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', required=True)
    parser.add_argument('--runs', required=True)
    for option in ('links', 'overrides', 'fixes', 'planned-runs'):
        parser.add_argument('--' + option)
    parser.add_argument('--period', choices=('baseline', 'rerun', 'both'), default='baseline')
    parser.add_argument('--out', required=True)
    args = parser.parse_args(argv)
    try:
        config = io.load_config(args.config)
        paths = {kind: getattr(args, kind) for kind in io.HEADERS}
        # Prevent a dedicated report filename from aliasing any input, including symlinks.
        inputs = [Path(p).resolve() for p in [args.config, *paths.values()] if p]
        for name in io.REPORTS:
            destination = Path(args.out, name).resolve()
            io.require(destination not in inputs, f'output would overwrite input: {destination}')
            for source in inputs:
                io.require(not destination.exists() or not source.exists() or not destination.samefile(source), f'output aliases input: {destination}')
        with io.database() as db:
            io.load_inputs(db, paths, config)
            summary = reporting.deployment_summary(db)
            planned = args.planned_runs is not None
            reporting.prepare(db, args.period == 'both', planned, summary)
            periods = ('baseline', 'rerun') if args.period == 'both' else (args.period,)
            generated = io.write_reports(db, config, args.out, (
                reporting.result_rows(db, periods, planned), reporting.detail_rows(db, periods), reporting.deployment_rows(db, summary)))
            for period in periods:
                c = reporting.counts(db, period, 'total', '', '', planned)
                plan = f"; expected={c['expected']}, missing={c['missing']}" if planned else '; expected/missing not supplied'
                print(f"{period}: recorded={c['recorded']}, completed={c['completed']}, failed={c['failed']}, unavailable={c['unavailable']}{plan}")
                citation_coverage = []
                for target in ('convorecs', 'arbiter'):
                    n = db.execute("SELECT count(*) FROM scores s JOIN runs r ON r.id=s.run_id WHERE r.period=? AND s.target=? AND s.metric='citation' AND s.final!='unknown'", (period, target)).fetchone()[0]
                    citation_coverage.append(f"{target}={n}/{c['completed']}")
                print('  Scorable official-site citation coverage (completed runs): ' + ', '.join(citation_coverage))
            for path in generated:
                print(path)
        return 0
    except (io.ValidationError, OSError, UnicodeError, sqlite3.Error, OverflowError) as exc:
        print(f'Error: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
