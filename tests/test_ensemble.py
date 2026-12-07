import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

import ensemble
from model import BALLS

TZ = ZoneInfo('Asia/Shanghai')


class EnsembleBasics(unittest.TestCase):
    def test_distributions_sum_to_20(self):
        ens = ensemble.Ensemble()
        draws = [list(range(1, 21)), list(range(11, 31)), list(range(21, 41))]
        for d in draws:
            ens.observe(d)
        for name, dist in ens.distributions().items():
            self.assertEqual(len(dist), 80, name)
            self.assertAlmostEqual(sum(dist), 20.0, places=6, msg=name)
            self.assertTrue(all(0.0 <= p <= 20.0 for p in dist), name)

    def test_ranking_is_permutation(self):
        ens = ensemble.Ensemble()
        for i in range(50):
            ens.observe(sorted(((i * 7 + j * 3) % 80) + 1 for j in range(20)))
        ranking, probs, _ = ens.predict('2026999')
        self.assertEqual(sorted(ranking), list(BALLS))
        self.assertAlmostEqual(sum(probs), 20.0, places=6)

    def test_gm11_constant_series(self):
        self.assertAlmostEqual(ensemble.gm11_predict([2.0] * 10), 2.0, places=5)

    def test_gm11_short_series(self):
        self.assertIsNone(ensemble.gm11_predict([1.0, 2.0]))

    def test_no_lock_after_cutoff(self):
        # Last draw 2026-12-06; at 2026-12-07 21:30 the next issue's 21:00
        # cutoff has passed, so no lock may be created.
        ens = ensemble.Ensemble()
        series = [{'issue': '2026326', 'date': '2026-12-06',
                   'numbers': list(range(1, 21))}]
        clock = datetime(2026, 12, 7, 21, 30, tzinfo=TZ)
        self.assertIsNone(ensemble.new_lock(ens, series, {}, clock, []))

    def test_lock_before_cutoff(self):
        ens = ensemble.Ensemble()
        series = [{'issue': '2026326', 'date': '2026-12-06',
                   'numbers': list(range(1, 21))}]
        clock = datetime(2026, 12, 7, 12, 0, tzinfo=TZ)
        lock = ensemble.new_lock(ens, series, {}, clock, [])
        self.assertIsNotNone(lock)
        self.assertEqual(lock['issue'], '2026327')
        self.assertTrue(ensemble.nested_valid(lock['groups']))
        self.assertTrue(ensemble.nested_valid(lock['predictions']))


if __name__ == '__main__':
    unittest.main()
