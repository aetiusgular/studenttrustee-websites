"""The shrink guard's baseline: last night's counts, however many targets save the manifest tonight."""
import json
import os
import shutil
import tempfile
import unittest


class PreviousCounts(unittest.TestCase):
    def setUp(self):
        from tools.legislation import common
        self.tmp = tempfile.mkdtemp()
        self.old_path = common.Manifest.PATH
        common.Manifest.PATH = os.path.join(self.tmp, 'manifest.json')
        with open(common.Manifest.PATH, 'w') as fh:     # last night
            json.dump({'counts': {'ca_bills': 5065, 'us_bills': 500}, 'count_scopes': {'ca_bills': '20252026'}}, fh)
        self.old_run = os.environ.pop('LEGIS_RUN_ID', None)

    def tearDown(self):
        from tools.legislation import common
        common.Manifest.PATH = self.old_path
        shutil.rmtree(self.tmp, ignore_errors=True)
        os.environ.pop('LEGIS_RUN_ID', None)
        if self.old_run:
            os.environ['LEGIS_RUN_ID'] = self.old_run

    def night(self):
        """California empties, then two later targets save the manifest, as in a nightly run."""
        from tools.legislation import common
        m = common.Manifest()
        m.count('ca_bills', 0, scope='20252026')
        m.save()
        for _ in range(2):
            m = common.Manifest()
            m.count('us_bills', 510)
            m.save()
        with open(common.Manifest.PATH) as fh:
            return json.load(fh)

    def test_one_run_keeps_last_nights_counts_as_the_baseline(self):
        from tools.legislation import legislation_checks
        os.environ['LEGIS_RUN_ID'] = 'tonight'
        man = self.night()
        self.assertEqual(man['previous_counts']['ca_bills'], 5065)
        self.assertEqual(man['counts']['ca_bills'], 0)
        self.assertEqual(legislation_checks.shrink_failures(man),
                         ['ca_bills shrank from 5065 to 0 (set ALLOW_SHRINK=1 if this is expected)'])

    def test_the_next_run_starts_from_tonights_counts(self):
        os.environ['LEGIS_RUN_ID'] = 'tonight'
        self.night()
        os.environ['LEGIS_RUN_ID'] = 'tomorrow'
        from tools.legislation import common
        self.assertEqual(common.Manifest().data['previous_counts']['ca_bills'], 0)

    def test_without_a_run_id_each_save_is_its_own_baseline(self):
        """A single target run by hand behaves as before."""
        man = self.night()
        self.assertEqual(man['previous_counts']['ca_bills'], 0)


if __name__ == '__main__':
    unittest.main()
