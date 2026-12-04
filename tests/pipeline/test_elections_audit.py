"""The twice-yearly elections check: what it flags and what it leaves alone."""
import json
import os
import shutil
import tempfile
import unittest
from datetime import date, datetime

from tools.legislation import elections_audit as audit


def write(root, rel, obj):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as fh:
        json.dump(obj, fh)
    return path


DEADLINES = {'registration': '2028-10-10', 'mail_request': '2028-10-27', 'mail_return': None,
             'early_start': '2028-10-14', 'early_end': '2028-11-06'}


class ElectionsAuditTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.data = os.path.join(self.tmp, 'data')
        self.ballots = os.path.join(self.tmp, 'ballots')
        os.makedirs(self.ballots)
        self.now = datetime(2028, 1, 5, 16, 17)
        self.day = self.now.date()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def setup_current(self):
        """A fully current set of records for the 2028 cycle."""
        self.sites = write(self.tmp, 'sites.json', {
            'cycle': 2028, 'general_election': '2028-11-07', 'checked': '2027-12-20',
            'states': {'CA': dict(DEADLINES, office='CA SoS', site='https://ca.example'),
                       'TX': dict(DEADLINES, office='TX SoS', site='https://tx.example')}})
        write(self.data, 'manifest.json', {'generated_at': '2028-01-05T08:10:00Z', 'sources': {
            'fec-candidates': {'level': 'election', 'status': 'ok', 'last_success_at': '2028-01-05T08:10:00Z', 'name': 'FEC'},
            'google-civic-elections': {'level': 'election', 'status': 'ok', 'last_success_at': '2028-01-05T08:10:00Z', 'name': 'Civic'},
            'election-sites': {'level': 'election', 'status': 'ok', 'last_success_at': '2028-01-05T08:10:00Z'},
            'ca-certified-ballot': {'level': 'election', 'status': 'ok', 'last_success_at': '2027-01-01T00:00:00Z'},
            'congress': {'level': 'federal', 'status': 'stale', 'last_success_at': '2020-01-01T00:00:00Z'}}})
        write(self.data, 'elections/calendar.json', {'elections': [
            {'state': 'CA', 'date': '2028-03-07'}, {'state': 'TX', 'date': '2028-03-07'}]})
        write(self.data, 'elections/states.json', {'states': [{'code': 'CA', 'site_reachable': True},
                                                              {'code': 'TX', 'site_reachable': True}]})
        write(self.ballots, 'ca-2028.json', {})

    def run_audit(self):
        return audit.audit(self.day, data_dir=self.data, sites_path=self.sites, ballots_dir=self.ballots, now=self.now)

    def test_current_records_need_nothing(self):
        self.setup_current()
        problems, notes = self.run_audit()
        self.assertEqual(problems, [])
        self.assertEqual(notes, [])
        self.assertIn('Nothing needs action.', audit.report(self.day, problems, notes))

    def test_a_finished_cycle_is_flagged(self):
        """What the records looked like the month after the 2026 general."""
        self.setup_current()
        self.sites = write(self.tmp, 'sites.json', {
            'cycle': 2026, 'general_election': '2026-11-03', 'checked': '2026-10-18',
            'states': {'CA': dict(DEADLINES), 'TX': {k: None for k in DEADLINES}}})
        write(self.data, 'elections/calendar.json', {'elections': [{'state': 'LA', 'date': '2026-12-12'}]})
        problems, _ = self.run_audit()
        text = '\n'.join(problems)
        self.assertIn('last checked 2026-10-18', text)
        self.assertIn('still on the 2026 cycle; this is the 2028 cycle', text)
        self.assertIn('`general_election` (2026-11-03) has passed', text)
        self.assertIn('2 of 2 states show "none set"', text)
        self.assertIn('1 state has no deadlines entered', text)

    def test_unconfigured_and_failing_sources_are_flagged(self):
        self.setup_current()
        man = json.load(open(os.path.join(self.data, 'manifest.json')))
        man['sources']['fec-candidates'].update(status='not_configured', note='Needs a key')
        man['sources']['google-civic-elections'].update(status='stale', last_success_at='2027-10-01T00:00:00Z', error='HTTP 403')
        write(self.data, 'manifest.json', man)
        problems, _ = self.run_audit()
        text = '\n'.join(problems)
        self.assertIn('FEC is not configured', text)
        self.assertIn('Civic has not succeeded since 2027-10-01', text)
        self.assertIn('HTTP 403', text)
        # Hand-entered sources and non-election sources are not judged by age here.
        self.assertNotIn('ca-certified-ballot', text)
        self.assertNotIn('congress', text)

    def test_a_stopped_nightly_and_missing_ballot_are_flagged(self):
        self.setup_current()
        man = json.load(open(os.path.join(self.data, 'manifest.json')))
        man['generated_at'] = '2027-12-01T08:00:00Z'
        write(self.data, 'manifest.json', man)
        os.remove(os.path.join(self.ballots, 'ca-2028.json'))
        problems, _ = self.run_audit()
        text = '\n'.join(problems)
        self.assertIn('nightly refresh has not run since 2027-12-01', text)
        self.assertIn('No California ballot file for 2028', text)

    def test_dead_sites_are_a_note_not_a_problem(self):
        self.setup_current()
        write(self.data, 'elections/states.json', {'states': [{'code': 'CA', 'site_reachable': False},
                                                              {'code': 'TX', 'site_reachable': True}]})
        problems, notes = self.run_audit()
        self.assertEqual(problems, [])
        self.assertTrue(any('did not answer' in n and 'CA' in n for n in notes))

    def test_a_national_fallback_row_covers_every_state(self):
        self.setup_current()
        write(self.data, 'elections/calendar.json', {'elections': [{'state': 'US', 'date': '2028-11-07'}]})
        problems, _ = self.run_audit()
        self.assertFalse(any('none set' in p for p in problems))

    def test_cycle_for(self):
        self.assertEqual(audit.cycle_for(date(2027, 1, 5)), 2028)
        self.assertEqual(audit.cycle_for(date(2028, 7, 5)), 2028)


if __name__ == '__main__':
    unittest.main()
