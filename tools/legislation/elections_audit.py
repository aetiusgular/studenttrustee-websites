"""
Twice-yearly elections check (.github/workflows/elections-audit.yml, early January and early July).

The nightly refresh keeps the API-fed records current, but the state calendar, deadlines and
California ballot are entered by hand and only go stale on a schedule no API covers. This reads the
published records and the hand-maintained files and prints a Markdown checklist of what needs a
person: an old deadlines file, a cycle that has moved on, states with no upcoming election, blank
deadlines, sources that stopped succeeding or were never configured, and state sites that did not
answer. The workflow posts the checklist as a GitHub issue, which emails the repository owner.

Reads only local files. Run from the repository root with the data branch checked out at
studenttrustee/data/legislation (as the nightly does):

    python3 -m tools.legislation.elections_audit [--out report.md]

LEGIS_TODAY=YYYY-MM-DD pins the date, as everywhere else in the pipeline.
"""
import argparse
import json
import os
from datetime import date, datetime

from .common import DATA_DIR, today

HERE = os.path.dirname(os.path.abspath(__file__))
SITES_PATH = os.path.join(HERE, 'election-sites.json')
BALLOTS_DIR = os.path.join(HERE, 'election-ballots')
REPO = 'https://github.com/aetiusgular/studenttrustee-websites'

SITES_MAX_DAYS = 180       # the deadlines file is hand-checked; twice a year is the floor
SOURCE_MAX_DAYS = 30       # an API-fed source with no success in a month is broken, not slow
NIGHTLY_MAX_HOURS = 48
DEADLINE_FIELDS = ('registration', 'mail_request', 'mail_return', 'early_start', 'early_end')
HAND_ENTERED = ('election-sites', 'ca-certified-ballot')


def cycle_for(day):
    """Federal election cycles are even years; an odd year belongs to the next one."""
    return day.year if day.year % 2 == 0 else day.year + 1


def read_json(path, default=None):
    try:
        with open(path, encoding='utf-8') as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def parse_day(s):
    try:
        return date.fromisoformat((s or '')[:10])
    except ValueError:
        return None


def parse_time(s):
    try:
        return datetime.strptime(s, '%Y-%m-%dT%H:%M:%SZ')
    except (TypeError, ValueError):
        return None


def audit(day, data_dir=DATA_DIR, sites_path=SITES_PATH, ballots_dir=BALLOTS_DIR, now=None):
    """Returns (problems, notes): lists of Markdown lines. problems need action; notes are context."""
    now = now or datetime.utcnow()
    problems, notes = [], []
    sites = read_json(sites_path, {}) or {}
    manifest = read_json(os.path.join(data_dir, 'manifest.json'))
    calendar = read_json(os.path.join(data_dir, 'elections', 'calendar.json'), {}) or {}
    states = {r['code']: r for r in ((read_json(os.path.join(data_dir, 'elections', 'states.json'), {}) or {}).get('states') or [])}
    cycle = cycle_for(day)

    # 1. The nightly job itself
    if not manifest:
        problems.append('**The published records are missing.** No manifest.json in the data branch checkout.')
        manifest = {}
    else:
        gen = parse_time(manifest.get('generated_at'))
        if not gen or (now - gen).total_seconds() / 3600 > NIGHTLY_MAX_HOURS:
            problems.append('**The nightly refresh has not run since %s.** Check the "Nightly data refresh" workflow: '
                            '%s/actions/workflows/data-refresh.yml' % (manifest.get('generated_at') or 'never', REPO))

    # 2. The hand-checked deadlines file
    checked = parse_day(sites.get('checked'))
    if not checked or (day - checked).days > SITES_MAX_DAYS:
        problems.append('**Deadlines were last checked %s.** Re-check every state against its election office and the NCSL '
                        'tables, then update `checked` in `tools/legislation/election-sites.json`.' % (sites.get('checked') or 'never'))
    if (sites.get('cycle') or 0) < cycle:
        problems.append('**`election-sites.json` is still on the %s cycle; this is the %s cycle.** Set `cycle` and '
                        '`general_election`, and replace every state\'s deadlines with the %s dates.'
                        % (sites.get('cycle') or 'unknown', cycle, cycle))
    general = parse_day(sites.get('general_election'))
    if general and general < day:
        problems.append('**`general_election` (%s) has passed.** The map falls back to this date when it has nothing else.'
                        % sites.get('general_election'))

    # 3. The calendar: every state should have a next election once dates are announced
    upcoming = {}
    for row in calendar.get('elections') or []:
        d = parse_day(row.get('date'))
        if d and d >= day:
            upcoming.setdefault(row.get('state'), []).append(row)
    has_national = 'US' in upcoming
    codes = sorted((sites.get('states') or {}).keys())
    bare = [st for st in codes if st not in upcoming]
    if bare and not has_national:
        problems.append('**%d of %d states show "none set" on the map** (%d elections on the calendar). Add their next '
                        'elections (odd-year generals, primaries, special elections, runoffs): set the '
                        '`GOOGLE_CIVIC_API_KEY` secret, or add rows to `elections/calendar.json` on the `data` branch '
                        '(the nightly keeps future rows when it has no key). Missing: %s.'
                        % (len(bare), len(codes), sum(len(v) for v in upcoming.values()), ', '.join(bare)))

    # 4. Blank deadlines for the cycle on file
    blank = [st for st, row in sorted((sites.get('states') or {}).items())
             if all(row.get(f) in (None, '') for f in DEADLINE_FIELDS)]
    if blank:
        problems.append('**%s no deadlines entered** for %s: %s.'
                        % ('1 state has' if len(blank) == 1 else '%d states have' % len(blank), sites.get('cycle'), ', '.join(blank)))
    partly = [st for st, row in sorted((sites.get('states') or {}).items())
              if st not in blank and any(row.get(f) in (None, '') for f in ('registration', 'mail_request'))]
    if partly:
        notes.append('States missing the registration or mail-request deadline: %s.' % ', '.join(partly))

    # 5. Sources
    for sid, s in sorted((manifest.get('sources') or {}).items()):
        if s.get('level') != 'election':
            continue
        name = s.get('name') or sid
        if s.get('status') == 'not_configured':
            problems.append('**%s is not configured.** %s' % (name, s.get('note') or ''))
            continue
        if sid in HAND_ENTERED:
            continue
        ok = parse_time(s.get('last_success_at'))
        if not ok or (now - ok).days > SOURCE_MAX_DAYS:
            problems.append('**%s has not succeeded since %s** (status: %s). %s'
                            % (name, s.get('last_success_at') or 'never', s.get('status'), s.get('error') or ''))

    # 6. California's hand-entered ballot
    ballot = os.path.join(ballots_dir, 'ca-%d.json' % cycle)
    if not os.path.exists(ballot):
        problems.append('**No California ballot file for %d.** Enter the certified list in `tools/legislation/election-ballots/'
                        'ca-%d.json` once the Secretary of State publishes it.' % (cycle, cycle))
    ca = (manifest.get('sources') or {}).get('ca-certified-ballot') or {}
    if ca.get('note') and 'not yet entered' in ca['note']:
        notes.append('California ballot: %s' % ca['note'])

    # 7. State sites that did not answer at their last weekly check
    dead = sorted(st for st, row in states.items() if row.get('site_reachable') is False)
    if dead:
        notes.append('State election sites that did not answer at the last link check (often a block on GitHub\'s '
                     'servers; open each by hand and fix any that moved): %s.' % ', '.join(dead))
    return problems, notes


def report(day, problems, notes):
    lines = ['Twice-yearly check of the Elections records, %s.' % day.isoformat(), '']
    if problems:
        lines.append('## Needs action')
        lines += ['- [ ] ' + p.strip() for p in problems]
    else:
        lines.append('Nothing needs action.')
    if notes:
        lines += ['', '## Worth a look']
        lines += ['- ' + n for n in notes]
    lines += ['', 'Hand-maintained files: `tools/legislation/election-sites.json` (offices, deadlines, general election date) '
              'and `tools/legislation/election-ballots/`. Live source status: https://civic-initiative.com/elections/sources/',
              '', 'Opened by `.github/workflows/elections-audit.yml`. Run it again from the Actions tab after fixing.']
    return '\n'.join(lines) + '\n'


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--out', help='write the Markdown report here as well as to stdout')
    args = ap.parse_args(argv)
    day = today()
    problems, notes = audit(day)
    text = report(day, problems, notes)
    print(text)
    if args.out:
        with open(args.out, 'w', encoding='utf-8') as fh:
            fh.write(text)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
