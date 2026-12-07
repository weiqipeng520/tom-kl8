"""Exact 80-choose-20 combinatorics and prequential forecasting; no network."""
from collections import deque
from hashlib import sha256
from math import sqrt

BALLS = tuple(range(1, 81))
MODEL_VERSION = 'prequential-5-kill-and-prediction-v1'
BASE = 'uniform'
METHODS = (BASE, 'hot80', 'cold80', 'recent32')
KILL_SIZES = (10, 15, 20, 25, 30)
PREDICTION_SIZES = KILL_SIZES


def kill_sets(ranking):
    """Nested lowest-score candidates; these are statistical exclusions, not certainties."""
    return {str(k): sorted(ranking[-k:]) for k in KILL_SIZES}


def prediction_sets(ranking):
    """Nested highest-ranked candidates; these are reference groups, not guarantees."""
    return {str(k): sorted(ranking[:k]) for k in PREDICTION_SIZES}


def tiebreak(issue, num):
    return sha256(f'kl8-uniform-v1:{issue}:{num:02}'.encode()).digest()

class Engine:
    """Predict, then observe. Candidate selection sees ONLY earlier resolved rounds."""
    def __init__(self):
        self.history = deque(maxlen=80)
        self.scores = {m: deque(maxlen=120) for m in METHODS}

    def distributions(self):
        counts = [0]*80
        recent = [0.0]*80
        weight_sum = 0.0
        for index, nums in enumerate(reversed(self.history)):
            w = 0.5**(index/16) if index < 32 else 0.0
            weight_sum += w
            for n in nums:
                counts[n-1] += 1
                recent[n-1] += w
        # Beta-like shrinkage toward the fair 20/80 marginal. Predictions sum to 20.
        hot = [0.25 + 0.5*(n-len(self.history)*0.25)/(len(self.history)+24) for n in counts]
        # Limit the cold slope to the largest feasible uniform slope. Preserves
        # sum(p)=20 while keeping every marginal in [0, 1], even for extreme histories.
        length=len(self.history)
        slope=min(0.5,(length+24)/(3*length)) if length else 0.5
        cold = [max(0.0,0.25 - slope*(n-length*0.25)/(length+24)) for n in counts]
        fast = [0.25 + 0.5*(n-weight_sum*0.25)/(weight_sum+16) for n in recent]
        return {BASE:[0.25]*80,'hot80':hot,'cold80':cold,'recent32':fast}

    def ranking(self, issue, probs):
        return sorted(BALLS, key=lambda n:(-round(probs[n-1],12), tiebreak(issue,n)))

    def select(self):
        n = len(self.scores[BASE])
        out = {'rounds':n,'mean_brier':{},'decision':'baseline'}
        if n:
            out['mean_brier'] = {m:sum(self.scores[m])/n for m in METHODS}
        if n < 60:
            return BASE, out
        candidate = min(METHODS[1:],key=lambda m:out['mean_brier'][m])
        dif = [b-x for b,x in zip(self.scores[BASE],self.scores[candidate])]
        mu = sum(dif)/n
        se = sqrt(sum((x-mu)**2 for x in dif)/(n-1)/n)
        # Conservative selection heuristic, NOT a multiple-testing-adjusted p-value.
        if mu > max(0.0001,3*se):
            out['decision'] = 'candidate_passed_heuristic'
            return candidate,out
        return BASE,out

    def predict(self, issue):
        probs = self.distributions()
        chosen, evidence = self.select()
        rankings = {m:self.ranking(issue,p) for m,p in probs.items()}
        ranking=rankings[chosen]
        return {'model_version':MODEL_VERSION,'model':chosen,'selection':evidence,
                'ranking':ranking, 'kill_sets':kill_sets(ranking),
                'probabilities':probs[chosen],
                'candidates':probs, 'candidate_rankings':rankings}

    def observe(self, forecast, numbers):
        numbers = frozenset(numbers)
        metrics = {}
        for m, probs in forecast['candidates'].items():
            rank = forecast['candidate_rankings'][m]
            brier = sum(((i+1 in numbers)-p)**2 for i,p in enumerate(probs))/80
            self.scores[m].append(brier)
            metrics[m] = {'brier':brier,'top4':len(numbers.intersection(rank[:4])),
                          'top10':len(numbers.intersection(rank[:10]))}
        self.history.append(numbers)
        return metrics

    def warm(self, draws):
        for draw in draws:
            forecast = self.predict(draw['issue'])
            self.observe(forecast,draw['numbers'])
        return self
