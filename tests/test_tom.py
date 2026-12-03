import io
import json
import tempfile
from contextlib import redirect_stdout
from functools import partial
import unittest
from datetime import date, datetime
from pathlib import Path
from urllib.error import HTTPError
from unittest.mock import patch
from zoneinfo import ZoneInfo

import tom
from model import BALLS, KILL_SIZES, kill_sets, prediction_sets


def guangdong_table(*entries):
    rows = ['<tr><th>期号</th><th>中奖号码</th><th>详情</th></tr>']
    for issue, day, numbers in entries:
        balls = ''.join(f'<span class="lottery-ball">{n:02}</span>' for n in numbers)
        url = f'{tom.ORIGIN}/c/{day.replace("-", "/")}/1.shtml'
        rows.append(f'<tr><td>{issue}</td><td>{balls}</td><td><a href="{url}">公告详情</a></td></tr>')
    return '<table class="lottery-game-draw-table--kl8">' + ''.join(rows) + '</table>'


class OfficialSyncTests(unittest.TestCase):
    clock = datetime.fromisoformat('2020-10-30T10:00:00+08:00')
    first = ('2020001', '2020-10-28', list(range(1, 21)))
    second = ('2020002', '2020-10-29', list(range(2, 22)))

    def fixture(self, *entries, national=None):
        def get(url):
            if url == tom.GUANGDONG:
                return guangdong_table(*entries)
            if national is not None and url in national:
                return national[url]
            raise HTTPError(url, 403, 'Forbidden', None, None)
        return get

    def setUp(self):
        self.rows = {'2020001': tom.draw(*self.first, None)}

    def test_403_adds_verified_draw_without_rewriting_old_record(self):
        rows, sync = tom.online(self.rows, self.clock, get=self.fixture(self.second, self.first))
        self.assertEqual((sync['kind'], sync['latest']), ('backup', '2020002'))
        self.assertIn('HTTP Error 403', sync['primary_error'])
        self.assertEqual(rows['2020002']['numbers'], self.second[2])
        self.assertEqual(rows['2020002']['source'], 'guangdong')
        self.assertEqual(rows['2020001'], self.rows['2020001'])
        self.assertEqual(len(self.rows), 1)

    def test_lagging_national_data_tries_backup_next_morning(self):
        url = f'{tom.ORIGIN}/html5/c/2020/10/28/1.shtml'
        balls = ','.join(map(str, self.first[2]))
        article = (f'<title>快乐8第2020001期开奖公告</title>开奖日期：2020-10-28 '
                   f"<script>var kjh = '{balls}'.split(',')</script>")
        home = (f'<div class="kl8Qh-dom">2020001</div><div class="kl8XqLink-dom">{url}</div>'
                f'<div class="klRed-dom">[{balls}]</div>')
        _, sync = tom.online(self.rows, self.clock, get=self.fixture(self.second, self.first,
                                                                     national={tom.HOME: home, url: article}))
        self.assertEqual((sync['kind'], sync['latest']), ('backup', '2020002'))
        self.assertNotIn('primary_error', sync)

    def test_national_article_supersedes_matching_backup_provenance(self):
        rows, _ = tom.online(self.rows, self.clock, get=self.fixture(self.second, self.first))
        url = f'{tom.ORIGIN}/html5/c/2020/10/29/1.shtml'
        balls = ','.join(map(str, self.second[2]))
        article = (f'<title>快乐8第2020002期开奖公告</title>开奖日期：2020-10-29 '
                   f"<script>var kjh = '{balls}'.split(',')</script>")
        home = (f'<div class="kl8Qh-dom">2020002</div><div class="kl8XqLink-dom">{url}</div>'
                f'<div class="klRed-dom">[{balls}]</div>')
        updated, sync = tom.online(rows, self.clock, get=self.fixture(national={tom.HOME: home, url: article}))
        self.assertEqual(sync['kind'], 'partial')
        self.assertNotIn('source', updated['2020002'])
        self.assertEqual(updated['2020002']['numbers'], self.second[2])
        other_balls = ','.join(map(str, self.first[2]))
        conflict = self.fixture(national={tom.HOME: home.replace(balls, other_balls),
                                          url: article.replace(balls, other_balls)})
        with self.assertRaisesRegex(tom.SourceConflict, '已归档的广东福彩'):
            tom.online(rows, self.clock, get=conflict)
        self.assertEqual(rows['2020002']['source'], 'guangdong')

    def test_backup_refuses_gap_invalid_date_and_missing_anchor(self):
        for entries, error in (
            ((('2020003', '2020-10-29', self.second[2]), self.first), '历史缺期'),
            ((('2020002', '2020-10-30', self.second[2]), self.first), '开奖日历'),
            ((self.second,), '未覆盖档案末期'),
        ):
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                tom.online(self.rows, self.clock, get=self.fixture(*entries))

    def test_backup_refuses_to_disagree_with_archive_or_national_home(self):
        conflicting = ('2020001', '2020-10-28', self.second[2])
        with self.assertRaisesRegex(tom.SourceConflict, '已核验档案'):
            tom.online(self.rows, self.clock, get=self.fixture(self.second, conflicting))
        url = f'{tom.ORIGIN}/html5/c/2020/10/29/1.shtml'
        balls = ','.join(map(str, self.first[2]))
        home = (f'<div class="kl8Qh-dom">2020002</div><div class="kl8XqLink-dom">{url}</div>'
                f'<div class="klRed-dom">[{balls}]</div>')
        with self.assertRaisesRegex(tom.SourceConflict, '全国福彩与广东福彩'):
            tom.online(self.rows, self.clock, get=self.fixture(self.second, self.first, national={tom.HOME: home}))

    def test_expected_draw_day_late_at_night_and_on_holidays(self):
        t = datetime.fromisoformat('2020-10-30T21:32:00+08:00')
        spans = [(date(2020, 10, 29), date(2020, 10, 31))]
        self.assertEqual(tom.expected_draw_day(self.clock, []), date(2020, 10, 29))
        self.assertEqual(tom.expected_draw_day(t, []), date(2020, 10, 30))
        self.assertEqual(tom.expected_draw_day(t, spans), date(2020, 10, 28))
        self.assertEqual(tom.expected_draw_day(self.clock, spans), date(2020, 10, 28))

    def test_scheduled_sync_waits_for_draw_then_settles_and_locks_once(self):
        clock = datetime.fromisoformat('2020-10-29T21:37:00+08:00')
        series = tom.audit(self.rows)
        selector, _, _, _ = tom.replay(series)
        previous = tom.new_lock(selector, series, {}, datetime.fromisoformat('2020-10-28T21:37:00+08:00'), [])
        online = tom.online
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            ledger = root/'store'
            old_lock_path = ledger/'locks/2020002.json'
            new_lock_path = ledger/'locks/2020003.json'
            outputs = root/'github-output'
            tom.atomic(old_lock_path, previous)
            original = old_lock_path.read_bytes()

            def run(*entries):
                outputs.write_text('', encoding='utf-8')
                with patch.object(tom, 'online', partial(online, get=self.fixture(*entries))), redirect_stdout(io.StringIO()):
                    tom.main()
                return json.loads((root/'_site/data/state.json').read_text(encoding='utf-8'))

            with (patch.object(tom, 'ROOT', root), patch.object(tom, 'archive', return_value=dict(self.rows)),
                  patch.object(tom, 'now', return_value=clock), patch.object(tom.shutil, 'copyfile'),
                  patch('sys.argv', ['tom.py', '--persist']),
                  patch.dict('os.environ', {'GITHUB_OUTPUT': str(outputs), 'KL8_CLOSED': ''})):
                stale = run(self.first)
                self.assertEqual(stale['sync']['kind'], 'pending')
                self.assertFalse(new_lock_path.exists())
                self.assertFalse((ledger/'results/2020002.json').exists())

                fresh = run(self.second, self.first)
                self.assertEqual(fresh['latest']['issue'], '2020002')
                self.assertEqual(fresh['sync']['kind'], 'backup')
                self.assertEqual(fresh['pending']['issue'], '2020003')
                self.assertEqual(fresh['pending']['target_by'], '2020-10-29T22:30:00+08:00')
                self.assertFalse(fresh['pending']['late'])
                self.assertEqual(old_lock_path.read_bytes(), original)
                output_values = dict(line.split('=', 1) for line in outputs.read_text(encoding='utf-8').splitlines())
                self.assertEqual(output_values['locked_issue'], '2020003')
                self.assertEqual(output_values['lock_timing'], 'on_time')
                settlement = ledger/'results/2020002.json'
                self.assertEqual(json.loads(settlement.read_bytes())[0]['status'], 'settled')

                locked_bytes, settled_bytes = new_lock_path.read_bytes(), settlement.read_bytes()
                self.assertEqual(run(self.second, self.first)['pending'], fresh['pending'])
                self.assertEqual(new_lock_path.read_bytes(), locked_bytes)
                self.assertEqual(settlement.read_bytes(), settled_bytes)


class TomTests(unittest.TestCase):
    def test_kill_sets_are_exact_nested_suffixes(self):
        ranking = list(BALLS)
        groups = kill_sets(ranking)
        self.assertEqual(list(groups), ['10', '15', '20', '25', '30'])
        for k in KILL_SIZES:
            self.assertEqual(len(groups[str(k)]), k)
            self.assertEqual(groups[str(k)], sorted(ranking[-k:]))
        self.assertTrue(set(groups['10']) < set(groups['15']) < set(groups['20']) < set(groups['25']) < set(groups['30']))

    def test_prediction_sets_are_exact_nested_prefixes(self):
        ranking = list(range(1,81))
        groups = prediction_sets(ranking)
        self.assertEqual(list(groups), ['10','15','20','25','30'])
        for k in KILL_SIZES:
            self.assertEqual(len(groups[str(k)]), k)
            self.assertEqual(groups[str(k)], list(range(1,k+1)))
        self.assertTrue(set(groups['10']) < set(groups['15']) < set(groups['20']) < set(groups['25']) < set(groups['30']))

    def test_official_article_reads_issue_date_and_kjh(self):
        html = '''<html><head><title>中国福利彩票“快乐8”第2026322期开奖公告</title></head>
        <body>开奖日期：2026-12-02 <script>var kjh = '01,02,03,04,05,06,07,08,09,10,11,12,13,14,15,16,17,18,19,20'.split(',')</script></body></html>'''
        t = datetime.fromisoformat('2026-12-02T21:40:00+08:00')
        r = tom.parse_article(html, 'https://www.cwl.gov.cn/html5/c/2026/12/02/999999.shtml', '2026322', t)
        self.assertEqual(r['numbers'], list(range(1,21)))
        self.assertEqual(r['date'], '2026-12-02')
        self.assertEqual(r['issue'], '2026322')

    def test_index_rejects_malformed_or_duplicate_issues(self):
        html = '''<ul class="list-point list-page-marb"><li><a href="/c/2026/12/02/1.shtml">福利彩票“快乐8”第2026322期</a><div class="fr">2026-12-02</div></li></ul>'''
        self.assertEqual(tom.parse_index(html)['2026322'], 'https://www.cwl.gov.cn/c/2026/12/02/1.shtml')
        with self.assertRaises(ValueError):
            tom.parse_index('<html></html>')

    def test_next_issue_lock_opens_on_draw_night_with_a_one_hour_target(self):
        last = {'issue':'2026315', 'date':'2026-11-25'}
        early = datetime.fromisoformat('2026-11-25T21:29:59+08:00')
        locktime = datetime.fromisoformat('2026-11-25T21:32:00+08:00')
        self.assertIsNone(tom.next_target(last, early, []))
        self.assertEqual(tom.next_target(last, locktime, []), (
            '2026316', '2026-11-26', '2026-11-26T21:00:00+08:00', '2026-11-25T22:30:00+08:00'))
        self.assertIsNone(tom.next_target(last, datetime.fromisoformat('2026-11-26T21:00:00+08:00'), []))
        self.assertEqual(tom.next_target({'issue': '2026355', 'date': '2026-12-31'},
                                        datetime.fromisoformat('2026-12-31T21:37:00+08:00'), [])[:2],
                         ('2027001', '2027-01-01'))

    def test_holiday_pause_and_post_cutoff(self):
        last = {'issue': '2026260', 'date': '2026-09-30'}
        spans = [(date(2026,10,1), date(2026,10,5))]
        plan = lambda s: tom.next_target(last, datetime.fromisoformat(s + '+08:00'), spans)
        self.assertIsNone(plan('2026-10-01T01:32:00'))
        self.assertIsNone(plan('2026-10-05T01:29:59'))
        self.assertEqual(plan('2026-10-05T01:32:00')[:2], ('2026261','2026-10-05'))
        self.assertIsNone(plan('2026-10-05T21:00:00'))
        self.assertIsNone(plan('2026-10-06T01:32:00'))

    def test_lock_is_stable_and_rejects_rewriting_existing_issue(self):
        last = {'issue':'2026315', 'date':'2026-11-25', 'numbers':list(range(1,21))}
        series = [last]
        instant = datetime.fromisoformat('2026-11-25T21:32:00+08:00')
        selector, _, _, _ = tom.replay(series)
        first = tom.new_lock(selector, series, {}, instant, [])
        self.assertEqual(first['issue'], '2026316')
        self.assertFalse(first['late'])
        self.assertEqual(first['target_by'], '2026-11-25T22:30:00+08:00')
        self.assertTrue(tom.nested_groups_valid(first['predictions']))
        self.assertEqual(len(set(first['groups']['10']) & set(first['predictions']['10'])), 0)
        self.assertIsNone(tom.new_lock(selector, series, {'2026316':first}, instant, []))
        self.assertEqual(tom.unseal(first), {k:v for k,v in first.items() if k!='sha256'})
        changed = dict(first, date='2026-11-27')
        with self.assertRaises(ValueError):
            tom.unseal(changed)

    def test_lock_after_one_hour_is_late_and_stops_before_next_draw_cutoff(self):
        series = [{'issue': '2026315', 'date': '2026-11-25', 'numbers': list(range(1, 21))}]
        selector, _, _, _ = tom.replay(series)
        for local_time, late in (('22:29:59', False), ('22:30:00', True), ('22:35:00', True)):
            with self.subTest(local_time=local_time):
                clock = datetime.fromisoformat(f'2026-11-25T{local_time}+08:00')
                self.assertIs(tom.new_lock(selector, series, {}, clock, [])['late'], late)
        clock = datetime.fromisoformat('2026-11-26T20:58:00+08:00')
        self.assertIsNone(tom.new_lock(selector, series, {}, clock, []))

    def test_official_settlement_records_actual_overlap_and_revision(self):
        groups = {str(k): sorted(BALLS[-k:]) for k in KILL_SIZES}
        base = {'issue':'2026316','date':'2026-11-26','created_at':'2026-11-26T01:32:00+08:00',
                'groups':groups,'sha256':'a'*64}
        drawn = sorted(BALLS[-10:]) + list(range(1,11))
        drawn = sorted(set(drawn))
        row = {'issue':'2026316','date':'2026-11-26','numbers':drawn}
        predictions = {str(k): sorted(BALLS[:k]) for k in KILL_SIZES}
        with tempfile.TemporaryDirectory() as folder:
            events = tom.settle({'2026316':base},{'2026316':row},Path(folder),True,
                                datetime.fromisoformat('2026-11-26T22:00:00+08:00'), {'2026316':predictions})
            record = events['2026316'][0]
            self.assertEqual(record['status'],'settled')
            self.assertEqual(record['counts']['10'],10)
            self.assertEqual(len(record['overlaps']['10']),10)
            self.assertEqual(record['prediction_counts']['10'],10)
            self.assertEqual(len(record['prediction_overlaps']['10']),10)
            persisted = json.loads((Path(folder)/'results/2026316.json').read_text())
            self.assertEqual(persisted,events['2026316'])
            later = datetime.fromisoformat('2026-11-27T13:00:00+08:00')
            self.assertEqual(tom.settle({'2026316':base},{'2026316':row},Path(folder),True,later), events)
            revised = {**row, 'numbers':list(range(1,21))}
            after = tom.settle({'2026316':base},{'2026316':revised},Path(folder),True,later)['2026316']
            self.assertEqual(after[0], record)
            self.assertEqual(len(after), 2)
            self.assertEqual(after[1]['counts'], {str(k):0 for k in KILL_SIZES})
            self.assertEqual(after[1]['lock'], record['lock'])

    def test_legacy_lock_prediction_sidecar_preserves_original_lock(self):
        seed = tom.archive(tom.ROOT/'data/official_seed.json.gz')
        series = tom.audit(seed)
        selector, _, _, _ = tom.replay(series)
        _, ranks = selector.predict('2026322')
        rank = ranks['uniform']
        legacy = {'issue':'2026322','date':'2026-12-02','created_at':'2026-12-02T14:44:54+08:00',
                  'cutoff_at':'2026-12-02T21:00:00+08:00','target_by':'2026-12-02T02:30:00+08:00',
                  'late':True,'estimated':True,'history_last':series[-1]['issue'],
                  'history_count':len(series),'method':'uniform','version':tom.MODEL,
                  'groups':kill_sets(rank)}
        sealed = tom.seal(legacy)
        before = json.loads(json.dumps(sealed))
        with tempfile.TemporaryDirectory() as folder:
            ledger = Path(folder)
            (ledger/'locks').mkdir()
            (ledger/'locks/2026322.json').write_text(tom.text(sealed), encoding='utf-8')
            records, groups = tom.ensure_prediction_records(ledger, {'2026322':sealed}, series, True)
            self.assertTrue(tom.nested_groups_valid(groups['2026322']))
            self.assertEqual(records['2026322']['lock_sha256'], sealed['sha256'])
            sidecar = json.loads((ledger/'predictions/2026322.json').read_text())
            self.assertEqual(tom.unseal(sidecar, '预测')['groups'], groups['2026322'])
            self.assertEqual(json.loads((ledger/'locks/2026322.json').read_text()), before)

    def test_device_receipt_matches_verified_draw_and_time(self):
        clock = datetime.fromisoformat('2026-12-02T14:00:00+08:00')
        row = {'issue': '2026321', 'date': '2026-12-01', 'numbers': list(range(1, 21))}
        receipt = {'kind': 'pending', 'time': '2026-12-01T21:40:00+08:00',
                   'latest': row['issue'], 'draw_sha256': tom.sha(tom.text(row).encode())}
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self.assertIsNone(tom.ledger_receipt(root, [row], clock))
            tom.atomic(root/'receipt.json', receipt)
            result = tom.ledger_receipt(root, [row], clock)
            self.assertEqual((result['kind'], result['verified_kind'], result['time']),
                             ('device', 'pending', receipt['time']))
            self.assertIsNone(tom.ledger_receipt(root, [{**row, 'numbers': list(range(2, 22))}], clock))
            tom.atomic(root/'receipt.json', {**receipt, 'time': '2026-12-02T15:00:00+08:00'})
            with self.assertRaises(ValueError):
                tom.ledger_receipt(root, [row], clock)

    def test_current_official_archive_is_contiguous(self):
        rows, locks = tom.restore(tom.ROOT/'data/official_seed.json.gz',tom.ROOT/'store')
        series = tom.audit(rows)
        self.assertEqual(series[0]['issue'],'2020001')
        self.assertGreaterEqual(series[-1]['issue'],'2026321')
        self.assertGreaterEqual(len(series),2142)
        self.assertTrue({'2026316','2026317','2026318','2026319','2026320','2026321'} <= set(rows))
        self.assertIsInstance(locks,dict)


if __name__ == '__main__':
    unittest.main()
