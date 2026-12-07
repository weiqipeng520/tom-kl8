#!/usr/bin/env python3
"""Build Tom's GitHub Pages dashboard from the official snapshot and append-only ledger."""
import argparse
import csv
import gzip
import hashlib
from collections import Counter, deque
from datetime import date, datetime, time, timedelta
from functools import lru_cache
from html import unescape
from math import comb, sqrt
import json
import os
from pathlib import Path
import re
import shutil
from tempfile import NamedTemporaryFile
from http.client import HTTPException
from urllib.parse import urljoin
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zoneinfo import ZoneInfo

from model import BALLS, Engine, METHODS, KILL_SIZES, kill_sets, prediction_sets

ROOT = Path(__file__).resolve().parent
TZ = ZoneInfo('Asia/Shanghai')
ORIGIN = 'https://www.cwl.gov.cn'
SOURCE = ORIGIN + '/html5/ygkj/wqkjgg/kl8/'
INDEX = ORIGIN + '/ygkj/kl8/wqkj/list.shtml'
HOME = ORIGIN + '/html5/'
GUANGDONG = 'https://www.gdfc.org.cn/lottery/kl8.html?period=100'
ARTICLE = re.compile(r'https://www\.cwl\.gov\.cn/(?:html5/)?c/(\d{4})/(\d\d)/(\d\d)/\d+\.shtml')
SYNC_ERRORS = (OSError, ValueError, HTTPException)
SEED_SHA = '7262d196162c0557c2ae6c01d1c21ae985a7110b3d69dbeeb7164828340d3eb9'
MODEL = 'tom-walk-forward-v1'
FIRST = ('2020001', '2020-10-28')
CUT = time(21)
DRAW_TIME = time(21, 30)
SYNC_START = time(21, 32)
LOCK_WINDOW = timedelta(hours=1)
REOPEN_START = time(1, 30)
REOPEN_TARGET = time(2, 30)
HOLDOUT = '2025-01-01'  # Reporting split. Not proof of prospective or independently held-out performance.


def now():
    return datetime.now(TZ)


def stamp(t):
    return t.isoformat(timespec='seconds')


def text(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(',', ':'), sort_keys=True, allow_nan=False) + '\n'


def sha(data):
    return hashlib.sha256(data).hexdigest()


def atomic(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with NamedTemporaryFile(dir=path.parent, mode='w', encoding='utf-8', delete=False) as out:
            tmp = Path(out.name)
            out.write(text(obj))
        tmp.chmod(0o644)
        tmp.replace(path)
    except BaseException:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
        raise


def parse_issue(issue):
    if not re.fullmatch(r'20\d{5}', issue):
        raise ValueError('无效期号')
    year = int(issue[:4])
    days = 366 if year % 4 == 0 and (year % 100 != 0 or year % 400 == 0) else 365
    if not 1 <= int(issue[4:]) <= days:
        raise ValueError('无效期号')
    return issue


def nums(value):
    if not re.fullmatch(r'\s*\d{1,2}(?:\s*,\s*\d{1,2}){19}\s*', value):
        raise ValueError('官网号码字段格式异常')
    a = sorted(map(int, value.split(',')))
    if len(set(a)) != 20 or not 1 <= a[0] <= a[-1] <= 80:
        raise ValueError('官网号码重复或超界')
    return a


def article_url(url):
    if not ARTICLE.fullmatch(url):
        raise ValueError('不是已识别的福彩公告地址')
    return url


def draw(issue, day, numbers, url, checked_at=None, source=None):
    parse_issue(issue)
    if date.fromisoformat(day).isoformat() != day or day[:4] != issue[:4]:
        raise ValueError('期号与开奖日期不一致')
    if numbers != nums(','.join(map(str, numbers))):
        raise ValueError('号码不是规范的 20 码排序')
    if url is not None:
        article_url(url)
    item = {'issue': issue, 'date': day, 'numbers': numbers, 'url': url, 'checked_at': checked_at}
    if source is not None:
        if source != 'guangdong':
            raise ValueError('未知的开奖备用来源')
        item['source'] = source
    return item


def archive(seed):
    payload = seed.read_bytes()
    if sha(payload) != SEED_SHA:
        raise ValueError('历史快照完整性校验失败')
    rows = {}
    for raw in json.loads(gzip.decompress(payload)):
        url = ORIGIN + raw.get('detailsLink', '')
        item = draw(raw['code'], raw['date'][:10], nums(raw['red']), url if ARTICLE.fullmatch(url) else None)
        if item['issue'] in rows:
            raise ValueError('历史快照期号重复')
        rows[item['issue']] = item
    return rows


def audit(rows):
    series = sorted(rows.values(), key=lambda r: r['issue'])
    if not series or (series[0]['issue'], series[0]['date']) != FIRST:
        raise ValueError('历史不是从首期开始')
    for a, b in zip(series, series[1:]):
        ia, ib = a['issue'], b['issue']
        contiguous = (int(ib) == int(ia) + 1 if ia[:4] == ib[:4]
                      else int(ib[:4]) == int(ia[:4]) + 1 and ib.endswith('001'))
        if not contiguous or a['date'] >= b['date']:
            raise ValueError(f'历史缺期或日期异常：{ia} → {ib}')
    return series


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch(url):
    if url not in (HOME, INDEX, GUANGDONG):
        article_url(url)
    req = Request(url, headers={'User-Agent': 'Tom-KL8/1.0 (public draw announcements)', 'Accept': 'text/html'})
    with build_opener(NoRedirect()).open(req, timeout=12) as response:
        body = response.read(1_500_001)
        if len(body) > 1_500_000 or 'html' not in response.headers.get('Content-Type', '').lower():
            raise ValueError('官网响应格式异常')
        return body.decode('utf-8-sig')


def one(values, label):
    values = set(values)
    if len(values) != 1:
        raise ValueError(f'官网字段缺失或冲突：{label}')
    return values.pop()


def parse_home(html):
    def tag(cls):
        return one(re.findall(rf'<div\b[^>]*class=[\'\"]{cls}[\'\"][^>]*>\s*([^<]+?)\s*</div>', html, re.I), cls)
    return parse_issue(tag('kl8Qh-dom')), article_url(urljoin(HOME, tag('kl8XqLink-dom'))), nums(tag('klRed-dom').strip('[]'))


def parse_index(html):
    region = one(re.findall(r'<ul\b[^>]*class=[\'\"][^\'\"]*\blist-page-marb\b[^\'\"]*[\'\"][^>]*>(.*?)</ul>', html, re.I | re.S), '列表')
    entries = {}
    for item in re.findall(r'<li\b[^>]*>(.*?)</li>', region, re.I | re.S):
        i = parse_issue(one(re.findall(r'快乐\s*8.{0,16}?第\s*(\d{7})', item, re.S), '列表期号'))
        url = article_url(urljoin(INDEX, one(re.findall(r'\bhref=[\'\"]([^\'\"]+)', item, re.I), '公告链接')))
        if i in entries:
            raise ValueError('官网列表期号重复')
        # Index publication date can differ from article draw date.
        entries[i] = url
    if not entries:
        raise ValueError('官网列表为空')
    return entries


def parse_article(html, url, expected, clock):
    title = one(re.findall(r'<title\b[^>]*>([^<]+)</title>', html, re.I), '公告标题')
    issue = one(re.findall(r'快乐\s*8.{0,16}?第\s*(\d{7})\s*期', title), '公告期号')
    if issue != expected or '开奖公告' not in title:
        raise ValueError('公告不是预期的快乐8期号')
    day = one(re.findall(r'开奖日期\s*[：:]\s*(\d{4}-\d\d-\d\d)', html), '开奖日期')
    if date.fromisoformat(day) > clock.date():
        raise ValueError('公告开奖日期在未来')
    field = one(re.findall(r'''\bvar\s+kjh\s*=\s*['"]([^'"\r\n]+)['"]\s*\.split\(\s*['"],['"]\s*\)''', html), '开奖号')
    return draw(issue, day, nums(field), article_url(url), stamp(clock))


class SourceConflict(ValueError):
    """Sources disagree about a draw; do not silently switch sources."""


def result_key(row):
    return row['date'], row['numbers']


def on_break(day, spans):
    return any(a <= day < b for a, b in spans)


def expected_draw_day(clock, spans):
    day = clock.date() - timedelta(days=clock.time() < SYNC_START)
    while on_break(day, spans):
        day -= timedelta(days=1)
    return day


def parse_guangdong(html, clock):
    table = one(re.findall(r'<table\b[^>]*\blottery-game-draw-table--kl8\b[^>]*>(.*?)</table\s*>',
                           html, re.I | re.S), '广东福彩快乐8开奖表')
    entries = {}
    for tr in re.findall(r'<tr\b[^>]*>(.*?)</tr\s*>', table, re.I | re.S):
        cells = re.findall(r'<td\b[^>]*>(.*?)</td\s*>', tr, re.I | re.S)
        if not cells:
            continue
        if len(cells) != 3:
            raise ValueError('广东福彩开奖行格式异常')
        issue = parse_issue(cells[0].strip())
        url = article_url(unescape(one(re.findall(r'''\bhref\s*=\s*["']([^"']+)["']''', cells[2], re.I), '广东福彩公告链接')))
        day = '-'.join(ARTICLE.fullmatch(url).groups())
        if issue in entries or date.fromisoformat(day) > clock.date():
            raise ValueError('广东福彩期号重复或日期在未来')
        fields = re.findall(r'''<span\b[^>]*\bclass=["']lottery-ball["'][^>]*>\s*(\d{1,2})\s*</span\s*>''', cells[1], re.I)
        entries[issue] = draw(issue, day, nums(','.join(fields)), url, stamp(clock), 'guangdong')
    if not entries:
        raise ValueError('广东福彩开奖表为空')
    return entries


def with_guangdong(rows, clock, spans, get, observed):
    regional = parse_guangdong(get(GUANGDONG), clock)
    tip = max(rows)
    if tip not in regional:
        raise ValueError('广东福彩开奖表未覆盖档案末期，不能接续')
    if regional[tip]['date'] != rows[tip]['date'] or any(
            rows[key]['numbers'] != regional[key]['numbers'] for key in rows.keys() & regional.keys()):
        raise SourceConflict('广东福彩与已核验档案的日期或号码不一致')
    for key in regional.keys() & observed.keys():
        day, numbers = observed[key]
        if regional[key]['numbers'] != numbers or (key > tip and day and regional[key]['date'] != day):
            raise SourceConflict(f'{key} 期全国福彩与广东福彩数据不一致')
    candidate = dict(rows)
    day = date.fromisoformat(rows[tip]['date'])
    for issue in sorted(key for key in regional if key > tip):
        day += timedelta(days=1)
        while on_break(day, spans):
            day += timedelta(days=1)
        row = regional[issue]
        if row['date'] != day.isoformat():
            raise ValueError(f'{issue} 期广东福彩公告链接日期与开奖日历不一致')
        candidate[issue] = row
    audit(candidate)
    return candidate, {'kind': 'backup', 'time': stamp(clock), 'latest': max(candidate),
                       'note': '由广东福彩官方开奖表核验', 'source': GUANGDONG}


def online_national(rows, clock, recheck, get, observed):
    index_error = home_error = None
    try:
        index = parse_index(get(INDEX))
    except (OSError, ValueError, HTTPException) as e:
        index, index_error = {}, str(e)
    try:
        issue, link, numbers = parse_home(get(HOME))
    except (OSError, ValueError, HTTPException) as e:
        issue, link, numbers, home_error = '', None, None, str(e)
    links = dict(index)
    if issue:
        links[issue] = link
        observed[issue] = (None, numbers)
    if not links:
        raise ValueError(f'官网首页和索引均不可读：{home_error} / {index_error}')
    latest = max(links)
    if latest < max(rows):
        raise ValueError(f'官网响应比已保存档案更旧（{latest}）')
    candidate = dict(rows)
    newest = set(sorted(links)[-(20 if recheck else 1):])
    redirects = lambda u: u.replace(ORIGIN + '/c/', ORIGIN + '/html5/c/', 1)
    for key in sorted(links):
        old = rows.get(key)
        if not old or key in newest or old.get('source') == 'guangdong':
            url = redirects(links[key])
            row = parse_article(get(url), url, key, clock)
            if key == issue and row['numbers'] != numbers:
                raise SourceConflict('官网首页与公告开奖号不一致，稍后复查')
            observed[key] = result_key(row)
            from_backup = old is not None and old.get('source') == 'guangdong'
            if from_backup and result_key(old) != result_key(row):
                raise SourceConflict(f'{key} 期全国福彩公告与已归档的广东福彩数据不一致')
            if not old or result_key(old) != result_key(row) or from_backup:
                candidate[key] = row
    audit(candidate)  # Refuse to advance the series across a missing official issue.
    return candidate, {'kind': 'ok' if index and issue else 'partial', 'time': stamp(clock), 'latest': latest,
                       'note': '首页与静态索引均可读' if index and issue else '仅一个官网入口可读'}


def online(rows, clock, recheck=False, get=fetch, spans=()):
    observed = {}
    try:
        national, sync = online_national(rows, clock, recheck, get, observed)
    except SourceConflict:
        raise
    except SYNC_ERRORS as e:
        try:
            regional, sync = with_guangdong(rows, clock, spans, get, observed)
            return regional, {**sync, 'primary_error': str(e)}
        except SourceConflict:
            raise
        except SYNC_ERRORS as backup_error:
            raise ValueError(f'全国福彩：{e}；广东福彩：{backup_error}') from backup_error
    if date.fromisoformat(national[max(national)]['date']) >= expected_draw_day(clock, spans):
        return national, sync
    try:
        regional, backup_sync = with_guangdong(national, clock, spans, get, observed)
    except SourceConflict:
        raise
    except SYNC_ERRORS as e:
        return national, {**sync, 'backup_error': str(e)}
    return (regional, backup_sync) if max(regional) > max(national) else (national, sync)


def closed_dates():
    # No closure dates are built in: official market closures must be configured
    # from the official announcement via KL8_CLOSED so a guessed date can never
    # suppress or mis-time a lock.
    intervals = []
    for x in filter(None, os.environ.get('KL8_CLOSED', '').split(',')):
        a, b = x.strip().split(':')
        intervals.append((a, b))
    spans = [(date.fromisoformat(a), date.fromisoformat(b)) for a, b in intervals]
    if any(a >= b or (b - a).days > 45 for a, b in spans):
        raise ValueError('休市区间无效（起日含、末日不含，最长 45 天）')
    return spans


def next_target(last, clock, spans):
    base = date.fromisoformat(last['date'])
    target = base + timedelta(days=1)
    while on_break(target, spans):
        target += timedelta(days=1)
    if target > base + timedelta(days=1):
        # Do not create a lock during a configured multi-day closure.
        window_start = datetime.combine(target, REOPEN_START, TZ)
        target_by = datetime.combine(target, REOPEN_TARGET, TZ)
    else:
        window_start = datetime.combine(base, DRAW_TIME, TZ)
        target_by = window_start + LOCK_WINDOW
    cutoff = datetime.combine(target, CUT, TZ)
    if not window_start <= clock < cutoff:
        return None
    number = int(last['issue'][4:]) + 1 if target.year == base.year else 1
    return parse_issue(f'{target.year:04}{number:03}'), target.isoformat(), stamp(cutoff), stamp(target_by)


def counts(groups, actual):
    actual = set(actual)
    return {k: len(actual.intersection(v)) for k, v in groups.items()}


class Selector:
    """Score against the real objective: drawn numbers accidentally excluded (lower is better)."""
    def __init__(self):
        self.engine = Engine()
        self.diffs = {m: deque(maxlen=365) for m in METHODS if m != 'uniform'}

    def predict(self, issue):
        best, advantage = 'uniform', 0.0
        for m, history in self.diffs.items():
            n = len(history)
            if n < 180:
                continue
            mean = sum(history) / n
            se = sqrt(sum((x - mean)**2 for x in history) / (n-1) / n)
            if mean > max(.10, 3 * se) and mean > advantage:
                best, advantage = m, mean
        ranks = {m: self.engine.ranking(issue, probs) for m, probs in self.engine.distributions().items()}
        return best, ranks

    def observe(self, ranks, actual):
        metrics = {m: counts(kill_sets(rank), actual) for m, rank in ranks.items()}
        base = sum(metrics['uniform'].values()) / len(KILL_SIZES)
        for m, history in self.diffs.items():
            history.append(base - sum(metrics[m].values()) / len(KILL_SIZES))
        self.engine.history.append(frozenset(actual))
        return metrics


@lru_cache(maxsize=10)
def chance_zero(k):
    return comb(60, k) / comb(80, k)


def replay(series):
    selector = Selector()
    detail, choices = [], Counter()
    stats = {name: {m: {str(k): Counter() for k in KILL_SIZES} for m in (*METHODS, 'selected')}
             for name in ('all', 'recent', 'since2025')}
    prediction_stats = {name: {m: {str(k): Counter() for k in KILL_SIZES} for m in (*METHODS, 'selected')}
                        for name in ('all', 'recent', 'since2025')}
    for idx, row in enumerate(series):
        method, ranks = selector.predict(row['issue'])
        metric = selector.observe(ranks, row['numbers'])
        predicted = {m: counts(prediction_sets(rank), row['numbers']) for m, rank in ranks.items()}
        metric['selected'] = metric[method]
        predicted['selected'] = predicted[method]
        choices[method] += 1
        detail.append({'issue': row['issue'], 'method': method, 'counts': metric['selected'],
                       'uniform': metric['uniform'], 'prediction_counts': predicted['selected']})
        windows = ['all'] + (['recent'] if idx >= len(series)-365 else []) + (['since2025'] if row['date'] >= HOLDOUT else [])
        for window in windows:
            for method_name, group in metric.items():
                for k, value in group.items():
                    stats[window][method_name][k][value] += 1
            for method_name, group in predicted.items():
                for k, value in group.items():
                    prediction_stats[window][method_name][k][value] += 1
    def summary(hist):
        n = sum(hist.values())
        return {'n': n, 'mean': sum(h*c for h,c in hist.items())/n if n else None, 'zero': hist[0], 'hist': dict(hist)}
    report = {w: {m: {k: summary(h) for k,h in groups.items()} for m,groups in v.items()} for w,v in stats.items()}
    report['predictions'] = {w: {m: {k: summary(h) for k,h in groups.items()} for m,groups in v.items()}
                             for w,v in prediction_stats.items()}
    return selector, detail, report, dict(choices)


def seal(body):
    return {**body, 'sha256': sha(text(body).encode())}


def unseal(record, label='锁号'):
    body = {k: v for k,v in record.items() if k != 'sha256'}
    if seal(body) != record:
        raise ValueError(f'{label}摘要校验失败')
    return body


def nested_groups_valid(groups):
    return (isinstance(groups, dict) and set(groups) == set(map(str, KILL_SIZES)) and
            all(isinstance(groups[str(k)], list) and len(groups[str(k)]) == k and
                len(set(groups[str(k)])) == k and set(groups[str(k)]).issubset(BALLS)
                for k in KILL_SIZES) and
            all(set(groups[str(k)]).issubset(groups[str(j)])
                for k, j in zip(KILL_SIZES, KILL_SIZES[1:])))


def load_prediction_records(ledger, locks):
    records = {}
    directory = ledger/'predictions'
    if not directory.is_dir():
        return records
    for path in sorted(directory.glob('*.json')):
        record = json.loads(path.read_text(encoding='utf-8'))
        body = unseal(record, '预测')
        issue = body.get('issue')
        lock = locks.get(issue, {})
        if (path.stem != issue or issue not in locks or
                body.get('date') != lock.get('date') or
                body.get('lock_sha256') != lock.get('sha256') or
                body.get('history_last') != lock.get('history_last') or
                body.get('history_count') != lock.get('history_count') or
                not nested_groups_valid(body.get('groups'))):
            raise ValueError(f'预测档案与锁号不匹配：{path.name}')
        records[issue] = body
    return records


def ranking_at_lock(lock, series):
    boundary = lock.get('history_last')
    prior = [row for row in series if row['issue'] <= boundary]
    if not prior or prior[-1]['issue'] != boundary or len(prior) != lock.get('history_count'):
        raise ValueError(f'预测组缺少锁号时的历史依据：{lock["issue"]}')
    selector, _, _, _ = replay(prior)
    ranks = selector.predict(lock['issue'])[1]
    method = lock.get('method', 'uniform')
    return ranks.get(method, ranks['uniform'])


def prediction_groups_for_lock(lock, series, records=None):
    issue = lock['issue']
    if records and issue in records:
        return records[issue]['groups']
    if nested_groups_valid(lock.get('predictions')):
        return lock['predictions']
    return prediction_sets(ranking_at_lock(lock, series))


def ensure_prediction_records(ledger, locks, series, save):
    records = load_prediction_records(ledger, locks)
    groups = {}
    for issue, lock in sorted(locks.items()):
        groups[issue] = prediction_groups_for_lock(lock, series, records)
        if save and 'predictions' not in lock and issue not in records:
            body = {'issue': issue, 'date': lock['date'], 'lock_sha256': lock['sha256'],
                    'method': lock.get('method', 'uniform'), 'history_last': lock['history_last'],
                    'history_count': lock['history_count'], 'source': 'reconstructed-from-locked-ranking',
                    'groups': groups[issue]}
            atomic(ledger/'predictions'/f'{issue}.json', seal(body))
            records[issue] = body
    return records, groups


def new_lock(selector, series, locks, clock, spans):
    last = series[-1]
    plan = next_target(last, clock, spans)
    if not plan:
        return None
    issue, day, cutoff, deadline = plan
    if issue in locks or any(l['date'] == day for l in locks.values()):
        return None
    prior = {r['issue'] for r in series}
    if issue in prior or (clock + timedelta(minutes=2)) >= datetime.fromisoformat(cutoff):
        return None
    method, ranks = selector.predict(issue)
    return seal({'issue': issue, 'date': day, 'created_at': stamp(clock), 'cutoff_at': cutoff,
                 'target_by': deadline, 'late': clock >= datetime.fromisoformat(deadline), 'estimated': True,
                 'history_last': last['issue'], 'history_count': len(series), 'method': method,
                 'version': MODEL, 'groups': kill_sets(ranks[method]),
                 'predictions': prediction_sets(ranks[method])})


def settle(locks, rows, ledger, save, clock, prediction_groups=None):
    batches = {}
    prediction_groups = prediction_groups or {}
    for issue, lock in sorted(locks.items()):
        row = rows.get(issue)
        path = ledger/'results'/f'{issue}.json'
        events = json.loads(path.read_text(encoding='utf-8')) if path.is_file() else []
        if any(e['issue'] != issue or e['lock'] != lock['sha256'] for e in events):
            raise ValueError('结算与原锁号不匹配')
        if row:
            revision = sha(text([row['date'], row['numbers']]).encode())
            valid = (lock['date'] == row['date'] and datetime.fromisoformat(lock['created_at']) <
                     datetime.combine(date.fromisoformat(row['date']), CUT, TZ))
            actual = set(row['numbers'])
            if not events or events[-1]['draw_revision'] != revision:
                hits = {k: sorted(actual.intersection(v)) for k,v in lock['groups'].items()} if valid else {}
                forecast = {k: sorted(actual.intersection(v))
                            for k,v in prediction_groups.get(issue, {}).items()} if valid else {}
                events.append({'issue': issue, 'date': row['date'], 'lock': lock['sha256'], 'draw_revision': revision,
                               'settled_at': stamp(clock), 'status': 'settled' if valid else 'date_mismatch',
                               'overlaps': hits, 'counts': {k:len(v) for k,v in hits.items()},
                               'prediction_overlaps': forecast,
                               'prediction_counts': {k:len(v) for k,v in forecast.items()}})
                if save:
                    atomic(path, events)
            elif save and events and 'prediction_counts' not in events[-1] and valid:
                # Preserve an existing settlement and append only the missing prediction-group check.
                forecast = {k: sorted(actual.intersection(v))
                            for k,v in prediction_groups.get(issue, {}).items()}
                events.append({'issue': issue, 'date': row['date'], 'lock': lock['sha256'],
                               'draw_revision': revision, 'settled_at': stamp(clock), 'status': 'settled',
                               'overlaps': events[-1].get('overlaps', {}),
                               'counts': events[-1].get('counts', {}),
                               'prediction_overlaps': forecast,
                               'prediction_counts': {k:len(v) for k,v in forecast.items()},
                               'note': '追加预测分组核对；既有杀号结算与号码保持不变'})
                if save:
                    atomic(path, events)
        if events:
            batches[issue] = events
    return batches


def restore(seed, ledger):
    rows = archive(seed)
    for p in sorted((ledger/'draws').glob('*.json')):
        r = json.loads(p.read_text(encoding='utf-8'))
        if p.stem != r['issue']:
            raise ValueError('公告档案文件名与期号不符')
        item = draw(r['issue'], r['date'], r['numbers'], r['url'], r['checked_at'], r.get('source'))
        old = rows.get(p.stem)
        if old is not None and (old['date'], old['numbers']) != (item['date'], item['numbers']):
            raise ValueError(f'增量档案与历史快照冲突：{p.stem}')
        rows[p.stem] = item
    locks = {}
    lock_days = set()
    for p in sorted((ledger/'locks').glob('*.json')):
        record = json.loads(p.read_text(encoding='utf-8'))
        body = unseal(record)
        groups = body['groups']
        predictions = body.get('predictions')
        valid_groups = nested_groups_valid(groups)
        valid_predictions = predictions is None or nested_groups_valid(predictions)
        if (body['issue'] != p.stem or body['date'] in lock_days or not valid_groups or not valid_predictions):
            raise ValueError('锁号内容与期号或档位不符')
        lock_days.add(body['date'])
        locks[p.stem] = record
    audit(rows)
    return rows, locks


def build(out, series, locks, prediction_records, prediction_groups, events, sync, detail, stats, choices, clock, spans, selector_method):
    out.mkdir(parents=True, exist_ok=True)
    for asset in ('index.html', 'style.css', 'app.js'):
        shutil.copyfile(ROOT/'site'/asset, out/asset)
    (out/'.nojekyll').touch()
    revision = sha(text([series, locks, prediction_records, prediction_groups, events, detail]).encode())[:20]
    index = {x['issue']: x for x in series}
    pending = next((l for i,l in reversed(sorted(locks.items())) if i not in index and l['date'] >= clock.date().isoformat()), None)
    pending_predictions = prediction_groups.get(pending['issue']) if pending else None
    data = out/'data'
    archive_data = [{'draw':r,'test':b} for r,b in zip(reversed(series), reversed(detail))]
    atomic(data/f'history-{revision}.json', archive_data)
    live = [{'lock':l,'draw':index.get(i),'events':events.get(i,[]),
             'prediction_groups':prediction_groups.get(i)} for i,l in reversed(sorted(locks.items()))]
    atomic(data/'state.json', {'built_at': stamp(clock), 'source': SOURCE, 'latest': series[-1], 'first': series[0],
                              'total': len(series), 'pending': pending, 'pending_predictions': pending_predictions, 'live': live, 'sync': sync, 'stats': stats,
                              'choices': choices, 'revision': revision, 'history': f'history-{revision}.json',
                              'baseline': {str(k): {'mean': k/4, 'zero': chance_zero(k)} for k in KILL_SIZES},
                              'closed_today': any(a <= clock.date() < b for a,b in spans), 'model': MODEL,
                              'next_method': selector_method})
    with (out/'history.csv').open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.writer(f)
        w.writerow(['issue','date','numbers','official_url','backtest_model',
                    *(f'kill_drawn_{k}' for k in KILL_SIZES), *(f'prediction_hits_{k}' for k in KILL_SIZES)])
        for r,b in zip(series,detail):
            w.writerow([r['issue'],r['date'],' '.join(f'{n:02}' for n in r['numbers']),r['url'],b['method'],
                        *(b['counts'][str(k)] for k in KILL_SIZES),
                         *(b['prediction_counts'][str(k)] for k in KILL_SIZES)])
    return revision


def ledger_receipt(ledger, series, clock):
    path = ledger/'receipt.json'
    if not path.is_file():
        return None
    receipt = json.loads(path.read_text(encoding='utf-8'))
    last = series[-1]
    checked = datetime.fromisoformat(receipt['time'])
    if checked.tzinfo is None or checked > clock or receipt['kind'] not in ('ok', 'partial', 'backup', 'pending'):
        raise ValueError('无效的设备核验回执')
    if receipt['latest'] != last['issue'] or receipt['draw_sha256'] != sha(text(last).encode()):
        return None  # A newer archive superseded the device receipt.
    return {'kind': 'device', 'time': receipt['time'], 'latest': last['issue'],
            'verified_kind': receipt['kind'], 'note': '由已授权设备核验福彩官网'}


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--offline', action='store_true')
    mode.add_argument('--from-ledger', action='store_true', help='Publish the snapshot verified by the phone without fetching again')
    parser.add_argument('--record-sync', action='store_true', help='Save the verification receipt for --from-ledger (requires --persist)')
    parser.add_argument('--recheck', action='store_true', help='Recheck current official index, not the entire historical snapshot')
    parser.add_argument('--persist', action='store_true', help='Write official increments, settlements and eligible new locks')
    parser.add_argument('--no-lock', action='store_true')
    parser.add_argument('--output', type=Path, default=ROOT/'_site')
    a = parser.parse_args()
    if a.record_sync and (not a.persist or a.offline or a.from_ledger):
        parser.error('--record-sync requires an online --persist run')
    if a.from_ledger and (a.persist or a.recheck):
        parser.error('--from-ledger publishes existing records only')
    ledger = ROOT/'store'
    rows, locks = restore(ROOT/'data'/'official_seed.json.gz', ledger)
    previous = rows
    spans = closed_dates()
    if a.from_ledger:
        sync = ledger_receipt(ledger, audit(rows), now())
        if not sync:
            parser.error('没有与最新开奖匹配的设备核验回执')
    elif a.offline:
        sync = {'kind':'offline', 'time':None, 'note':'随包档案 · 未检查官网'}
    else:
        try:
            rows, sync = online(rows, now(), a.recheck, spans=spans)
        except SYNC_ERRORS as e:
            print(f'Official sync failed: {e}', flush=True)
            if a.record_sync:
                raise SystemExit(1) from None
            checked = now()
            receipt = ledger_receipt(ledger, audit(rows), checked)
            sync = ({**receipt, 'kind': 'error_device', 'attempted_at': stamp(checked),
                     'note': '云端官网核验失败，保留设备核验档案'} if receipt else
                    {'kind':'error', 'time':None, 'attempted_at':stamp(checked),
                     'note':'官网核验未完成，保留上次档案'})
    series = audit(rows)
    selector, detail, stats, choices = replay(series)
    clock = now()
    created = None
    verified = sync['kind'] in ('ok', 'partial', 'backup')
    save = a.persist and verified
    draw_behind = date.fromisoformat(series[-1]['date']) < expected_draw_day(clock, spans)
    if verified and draw_behind:
        sync = {**sync, 'kind': 'pending', 'note': '官方来源尚未补齐应开奖期'}
    if save:
        for i,r in rows.items():
            if r != previous.get(i):
                atomic(ledger/'draws'/f'{i}.json', r)
        if not a.no_lock and not draw_behind:
            created = new_lock(selector, series, locks, clock, spans)
            if created:
                path = ledger/'locks'/f"{created['issue']}.json"
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open('x', encoding='utf-8') as f:
                    f.write(text(created))
                locks[created['issue']] = created
    prediction_records, prediction_groups = ensure_prediction_records(ledger, locks, series, save)
    events = settle(locks, rows, ledger, save, clock, prediction_groups)
    if save and a.record_sync:
        atomic(ledger/'receipt.json', {**sync, 'draw_sha256': sha(text(series[-1]).encode())})
    rev = build(a.output, series, locks, prediction_records, prediction_groups, events, sync,
                detail, stats, choices, clock, spans, selector.predict(series[-1]['issue'])[0])
    if os.environ.get('GITHUB_OUTPUT'):
        with Path(os.environ['GITHUB_OUTPUT']).open('a', encoding='utf-8') as f:
            print('new_cutoff=' + (created['cutoff_at'] if created else ''), file=f)
            print('sync=' + sync['kind'], file=f)
            print('latest_issue=' + series[-1]['issue'], file=f)
            print('draw_behind=' + str(draw_behind).lower(), file=f)
            print('locked_issue=' + (created['issue'] if created else ''), file=f)
            print('lock_timing=' + (('late' if created['late'] else 'on_time') if created else ''), file=f)
    print(text({'total':len(series),'latest':series[-1]['issue'],'lock':created,'choices':choices,'revision':rev,'sync':sync}), end='')


if __name__ == '__main__':
    main()
