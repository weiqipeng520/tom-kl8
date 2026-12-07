#!/usr/bin/env python3
"""Ensemble lab for Tom KL8: Markov chain + grey-Markov GM(1,1) + co-occurrence
Bayes, combined into ONE scorer by geometric mean.

Standalone companion to the original system. It imports tom.py/model.py
read-only (archive, audit, sealing, timing rules) and never modifies them.
It writes only its own files:
  store/ensemble/<issue>.json          append-only ensemble locks
  store/ensemble_results/<issue>.json  append-only settlements
  <site>/data/ensemble.json            backtest + live lock for the web group
  <site>/ensemble.js                   renderer for the extra web group
  <site>/index.html                    generated copy gets one extra section
                                       injected; the source in site/ is untouched

Honesty contract: the three scorers are fused with fixed equal weights chosen
in advance, evaluated by the same walk-forward rule as the main system (each
draw is scored using only earlier draws). Historical means are published next
to the fair baseline k/4. No scorer is claimed to beat randomness.
"""
import argparse
import json
from math import exp, log, sqrt
from pathlib import Path

import tom
from model import BALLS, KILL_SIZES, kill_sets, prediction_sets, tiebreak

VERSION = 'ensemble-mgb-v1'
EPS = 1e-9


def normalize(raw):
    total = sum(raw)
    if total <= 0:
        return [0.25] * 80
    return [x * 20.0 / total for x in raw]


class Markov:
    """First-order per-ball transitions: P(drawn next | in last) vs (not in last),
    per-ball rates shrunk toward the global rates."""

    def __init__(self):
        self.n_in = [0] * 81
        self.hit_in = [0] * 81
        self.n_out = [0] * 81
        self.hit_out = [0] * 81

    def add_pair(self, prev, cur):
        for b in BALLS:
            if b in prev:
                self.n_in[b] += 1
                self.hit_in[b] += b in cur
            else:
                self.n_out[b] += 1
                self.hit_out[b] += b in cur

    def scores(self, last):
        if last is None or not sum(self.n_in):
            return [0.25] * 80
        g_in = sum(self.hit_in) / max(1, sum(self.n_in))
        g_out = sum(self.hit_out) / max(1, sum(self.n_out))
        raw = []
        for b in BALLS:
            if b in last:
                raw.append((self.hit_in[b] + 20 * g_in) / (self.n_in[b] + 20))
            else:
                raw.append((self.hit_out[b] + 20 * g_out) / (self.n_out[b] + 20))
        return normalize(raw)


def gm11_predict(series):
    """Standard GM(1,1): predict the next value of a non-negative series.
    Returns None when the fit is not usable."""
    n = len(series)
    if n < 4:
        return None
    x1 = []
    acc = 0.0
    for v in series:
        acc += v
        x1.append(acc)
    # Least squares for x0[k] = -a*z[k] + b, z = background values of x1.
    szz = sz = szx = sx = 0.0
    m = 0
    for k in range(1, n):
        z = 0.5 * (x1[k] + x1[k - 1])
        szz += z * z
        sz += z
        szx += z * series[k]
        sx += series[k]
        m += 1
    det = szz * m - sz * sz
    if abs(det) < 1e-12:
        return None
    # Normal equations for min sum (x0[k] + a*z[k] - b)^2:
    #   a*szz - b*sz = -szx ; -a*sz + b*m = sx
    a = (-szx * m + sz * sx) / det
    b = (szz * sx + szx * sz) / det
    if abs(a) < 1e-9:
        return sum(series) / n
    try:
        x1_next = (series[0] - b / a) * exp(-a * n) + b / a
        x1_cur = (series[0] - b / a) * exp(-a * (n - 1)) + b / a
    except OverflowError:
        return None
    return max(0.0, x1_next - x1_cur)


class GreyMarkov:
    """GM(1,1) on each ball's per-block (10 draws) appearance counts, with a
    Markov-style correction: balls whose recent block beat the grey forecast
    get a small residual boost, and vice versa."""

    BLOCK = 10
    WINDOW = 40

    def __init__(self):
        self.blocks = [[] for _ in range(81)]  # completed block counts per ball
        self.partial = [0] * 81
        self.in_block = 0
        self.counts = [0] * 81
        self.draws = 0

    def add_draw(self, numbers):
        self.draws += 1
        for b in numbers:
            self.partial[b] += 1
            self.counts[b] += 1
        self.in_block += 1
        if self.in_block == self.BLOCK:
            for b in BALLS:
                self.blocks[b].append(self.partial[b])
                self.partial[b] = 0
            self.in_block = 0

    def scores(self):
        if self.draws < 40:
            return normalize([self.counts[b] + 25.0 for b in BALLS])
        raw = []
        for b in BALLS:
            series = self.blocks[b][-self.WINDOW:]
            pred = gm11_predict(series)
            if pred is None:
                pred = sum(series) / len(series) if series else 2.5
            if len(series) >= 2:
                resid = series[-1] - (gm11_predict(series[:-1]) or series[-1])
                pred = max(0.0, pred + 0.25 * resid)
            raw.append(pred)
        return normalize(raw)


class CoBayes:
    """Naive-Bayes-style co-occurrence: score_b = mean over a in last draw of
    P(b in next | a in prev), Laplace-shrunk toward b's base rate."""

    def __init__(self):
        self.co = [[0] * 81 for _ in range(81)]
        self.pa = [0] * 81
        self.cnt = [0] * 81
        self.pairs = 0

    def add_pair(self, prev, cur):
        self.pairs += 1
        for a in prev:
            self.pa[a] += 1
            row = self.co[a]
            for b in cur:
                row[b] += 1
        for b in cur:
            self.cnt[b] += 1

    def scores(self, last):
        if last is None or not self.pairs:
            return [0.25] * 80
        alpha = 8.0
        raw = []
        for b in BALLS:
            base = (self.cnt[b] + 1) / (self.pairs + 5)
            s = 0.0
            for a in last:
                s += (self.co[a][b] + alpha * base) / (self.pa[a] + alpha)
            raw.append(s / len(last))
        return normalize(raw)


class Ensemble:
    """Predict, then observe. All three scorers see ONLY earlier draws."""

    def __init__(self):
        self.markov = Markov()
        self.grey = GreyMarkov()
        self.bayes = CoBayes()
        self.prev = None

    def distributions(self):
        return {'markov': self.markov.scores(self.prev),
                'grey': self.grey.scores(),
                'bayes': self.bayes.scores(self.prev)}

    def predict(self, issue):
        dists = self.distributions()
        fused = []
        for i in range(80):
            fused.append(exp(sum(log(max(d[i], EPS)) for d in dists.values()) / len(dists)))
        probs = normalize(fused)
        ranking = sorted(BALLS, key=lambda n: (-round(probs[n - 1], 12), tiebreak(issue, n)))
        return ranking, probs, dists

    def observe(self, numbers):
        cur = frozenset(numbers)
        if self.prev is not None:
            self.markov.add_pair(self.prev, cur)
            self.bayes.add_pair(self.prev, cur)
        self.grey.add_draw(cur)
        self.prev = cur


def replay(series):
    ens = Ensemble()
    kill = {str(k): [] for k in KILL_SIZES}
    pred = {str(k): [] for k in KILL_SIZES}
    detail = []
    for row in series:
        ranking, _, _ = ens.predict(row['issue'])
        actual = set(row['numbers'])
        kc = {k: len(actual.intersection(v)) for k, v in kill_sets(ranking).items()}
        pc = {k: len(actual.intersection(v)) for k, v in prediction_sets(ranking).items()}
        for k in KILL_SIZES:
            kill[str(k)].append(kc[str(k)])
            pred[str(k)].append(pc[str(k)])
        detail.append({'issue': row['issue'], 'counts': kc, 'prediction_counts': pc})
        ens.observe(row['numbers'])

    def stats(groups):
        return {k: {'n': len(v), 'mean': (sum(v) / len(v)) if v else None,
                    'zero': sum(1 for x in v if x == 0)} for k, v in groups.items()}
    return ens, detail, {'kill': stats(kill), 'prediction': stats(pred)}


def nested_valid(groups):
    return tom.nested_groups_valid(groups)


def load_locks(ledger):
    locks = {}
    directory = ledger / 'ensemble'
    if directory.is_dir():
        for path in sorted(directory.glob('*.json')):
            record = json.loads(path.read_text(encoding='utf-8'))
            body = tom.unseal(record, '组合锁号')
            if body.get('issue') != path.stem or not nested_valid(body.get('groups')) \
                    or not nested_valid(body.get('predictions')):
                raise ValueError(f'组合锁号内容不符：{path.name}')
            locks[path.stem] = record
    return locks


def new_lock(ens, series, locks, clock, spans):
    plan = tom.next_target(series[-1], clock, spans)
    if not plan:
        return None
    issue, day, cutoff, deadline = plan
    if issue in locks or any(l['date'] == day for l in locks.values()):
        return None
    if issue in {r['issue'] for r in series}:
        return None
    ranking, probs, _ = ens.predict(issue)
    return tom.seal({'issue': issue, 'date': day, 'created_at': tom.stamp(clock),
                      'cutoff_at': cutoff, 'target_by': deadline,
                      'late': clock >= tom.datetime.fromisoformat(deadline),
                      'history_last': series[-1]['issue'], 'history_count': len(series),
                      'method': VERSION, 'version': VERSION,
                      'groups': kill_sets(ranking), 'predictions': prediction_sets(ranking)})


def settle(locks, rows, ledger, save, clock):
    out = {}
    for issue, lock in sorted(locks.items()):
        path = ledger / 'ensemble_results' / f'{issue}.json'
        events = json.loads(path.read_text(encoding='utf-8')) if path.is_file() else []
        row = rows.get(issue)
        if row:
            from datetime import date, time as dtime
            revision = tom.sha(tom.text([row['date'], row['numbers']]).encode())
            valid = (lock['date'] == row['date'] and
                     tom.datetime.fromisoformat(lock['created_at']) <
                     tom.datetime.combine(date.fromisoformat(row['date']), tom.CUT, tom.TZ))
            if not events or events[-1]['draw_revision'] != revision:
                actual = set(row['numbers'])
                hits = {k: sorted(actual.intersection(v)) for k, v in lock['groups'].items()} if valid else {}
                fore = {k: sorted(actual.intersection(v)) for k, v in lock['predictions'].items()} if valid else {}
                events.append({'issue': issue, 'date': row['date'], 'lock': lock['sha256'],
                               'draw_revision': revision, 'settled_at': tom.stamp(clock),
                               'status': 'settled' if valid else 'date_mismatch',
                               'overlaps': hits, 'counts': {k: len(v) for k, v in hits.items()},
                               'prediction_overlaps': fore,
                               'prediction_counts': {k: len(v) for k, v in fore.items()}})
                if save:
                    tom.atomic(path, events)
        if events:
            out[issue] = events
    return out


SITE_JS = r"""
(function(){
  var SIZES=['10','15','20','25','30'];
  function esc(s){return String(s).replace(/[&<>"']/g,function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]})}
  function balls(nums,hot){return '<div class="balls">'+nums.map(function(n){return '<span class="ball'+(hot&&hot.indexOf(n)>=0?' hit':'')+'">'+String(n).padStart(2,'0')+'</span>'}).join('')+'</div>'}
  fetch('data/ensemble.json').then(function(r){return r.json()}).then(function(d){
    var el=document.getElementById('ensemble-body'); if(!el) return;
    var h='';
    var bt=d.backtest||{};
    h+='<p>回测（全部 '+((bt.kill&&bt.kill['30']&&bt.kill['30'].n)||0)+' 期，逐期只用此前开奖）：</p>';
    h+='<p>'+SIZES.map(function(k){var x=(bt.kill||{})[k]||{};return '杀号 '+k+' 码平均排中 '+(x.mean==null?'—':x.mean.toFixed(2))+'（基线 '+(Number(k)/4)+'）'}).join(' · ')+'</p>';
    h+='<p>'+SIZES.map(function(k){var x=(bt.prediction||{})[k]||{};return '预测 '+k+' 码平均命中 '+(x.mean==null?'—':x.mean.toFixed(2))+'（基线 '+(Number(k)/4)+'）'}).join(' · ')+'</p>';
    var l=d.pending||d.latest_lock;
    if(l){
      var ev=(d.events&&d.events[l.issue]&&d.events[l.issue].length)?d.events[l.issue][d.events[l.issue].length-1]:null;
      h+='<h3>第 '+esc(l.issue)+' 期 · 预计 '+esc(l.date)+(l.late?' · 延后生成':'')+(ev&&ev.status==='settled'?' · 已结算':' · 已锁定')+'</h3>';
      h+='<p>杀号组（排除参考，赛后排中越少越好）：</p>'+SIZES.map(function(k){return '<p>'+k+' 码'+(ev&&ev.counts?' · 排中 '+ev.counts[k]:'')+'</p>'+balls(l.groups[k]||[],ev?ev.overlaps[k]:null)}).join('');
      h+='<p>预测组（候选号码，赛后命中越多越好）：</p>'+SIZES.map(function(k){return '<p>'+k+' 码'+(ev&&ev.prediction_counts?' · 命中 '+ev.prediction_counts[k]:'')+'</p>'+balls(l.predictions[k]||[],ev?ev.prediction_overlaps[k]:null)}).join('');
    } else {
      h+='<p>暂无组合锁号。</p>';
    }
    el.innerHTML=h;
  }).catch(function(){var el=document.getElementById('ensemble-body'); if(el) el.textContent='组合实验组数据暂不可用。';});
})();
"""

SECTION = """
<section id="ensemble-lab" class="card">
  <h2>组合算法实验组</h2>
  <p>马尔可夫链 + 灰色马尔可夫 GM(1,1) + 共现贝叶斯，三种打分等权几何平均合成一份排序。与主系统相互独立、单独锁号结算；回测口径相同（逐期只用此前开奖），成绩与公平基线并列展示，不承诺跑赢随机。</p>
  <div id="ensemble-body"><p>加载中…</p></div>
</section>
<script src="ensemble.js"></script>
</body>"""


def build_site(out, backtest, locks, events, clock):
    out.mkdir(parents=True, exist_ok=True)
    data = out / 'data'
    data.mkdir(parents=True, exist_ok=True)
    ordered = [locks[k] for k in sorted(locks)]
    pending = None
    for lock in reversed(ordered):
        ev = events.get(lock['issue'])
        if not ev:
            pending = lock
            break
    payload = {'built_at': tom.stamp(clock), 'model': VERSION, 'backtest': backtest,
               'pending': pending, 'latest_lock': ordered[-1] if ordered else None,
               'events': events,
               'baseline': {str(k): k / 4 for k in KILL_SIZES}}
    tom.atomic(data / 'ensemble.json', payload)
    (out / 'ensemble.js').write_text(SITE_JS, encoding='utf-8')
    index = out / 'index.html'
    if index.is_file():
        html = index.read_text(encoding='utf-8')
        if 'id="ensemble-lab"' not in html and '</body>' in html:
            index.write_text(html.replace('</body>', SECTION, 1), encoding='utf-8')
    return payload


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--persist', action='store_true', help='Write ensemble locks and settlements')
    parser.add_argument('--output', type=Path, default=tom.ROOT / '_site')
    a = parser.parse_args()
    ledger = tom.ROOT / 'store'
    rows, _main_locks = tom.restore(tom.ROOT / 'data' / 'official_seed.json.gz', ledger)
    series = tom.audit(rows)
    spans = tom.closed_dates()
    clock = tom.now()
    ens, _detail, backtest = replay(series)
    locks = load_locks(ledger)
    created = None
    if a.persist:
        created = new_lock(ens, series, locks, clock, spans)
        if created:
            path = ledger / 'ensemble' / f"{created['issue']}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open('x', encoding='utf-8') as f:
                f.write(tom.text(created))
            locks[created['issue']] = created
    events = settle(locks, rows, ledger, a.persist, clock)
    build_site(a.output, backtest, locks, events, clock)
    print(tom.text({'model': VERSION, 'total': len(series),
                    'kill_mean': {k: v['mean'] for k, v in backtest['kill'].items()},
                    'prediction_mean': {k: v['mean'] for k, v in backtest['prediction'].items()},
                    'new_lock': created['issue'] if created else None}), end='')


if __name__ == '__main__':
    main()
