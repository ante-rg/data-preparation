from collections import Counter
from decimal import Decimal
from hashlib import sha256
from itertools import product
from math import asinh, exp, fsum, log, log1p, pi
from pathlib import Path
from random import Random
from statistics import median, stdev
import csv
import json
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np

from gambling_research.features import f4_models as models, f4_pilot as runner
from gambling_research.features.f4_data import (
    ANNOTATION_FIELDS, AccountSequences, RawBlock, build_batch, fit_currency_scales, fit_scaler, apply_scaler,
)
from gambling_research.features.f4_features import write_features
from gambling_research.features.f4_sampling import sample_fit_batch


def lse(logs):
    anchor = max(logs)
    return anchor + log(fsum(exp(v - anchor) for v in logs))


def density(x, mean, variance):
    return -fsum(log(2*pi*v) + (a-m)**2/v for a, m, v in zip(x, mean, variance))/2


def terms(model, positions, xs):
    weighted = {}
    for states in product(range(model.k), repeat=len(positions)):
        probs = [model.initial[states[0]]]
        for t, state in enumerate(states[1:], 1):
            probs.append(model.initial[state] if model.kind == 'gmm' else model.transition[states[t-1], state])
        if min(probs) <= 0:
            continue
        weighted[states] = fsum(map(log, probs)) + fsum(
            density(xs[t], model.means[state], model.variances[state])
            for t, state in zip(positions, states)
        )
    z = lse(weighted.values())
    return z, {path: exp(v-z) for path, v in weighted.items()}, max(weighted, key=weighted.get)


def oracle(model, xs, lengths):
    offset = 0
    ll, post, decoded, resets = [], [], [], []
    edge = [[0.0]*model.k for i in range(model.k)]
    for n in lengths:
        z, probs, path = terms(model, range(offset, offset+n), xs)
        ll.append(z)
        decoded += path
        for t in range(n):
            post.append([fsum(w for seq, w in probs.items() if seq[t] == i) for i in range(model.k)])
        resets.append(post[-n])
        for seq, w in probs.items():
            for a, b in zip(seq[:-1], seq[1:]):
                edge[a][b] += w
        offset += n
    return np.array(ll), np.array(post), np.array(decoded), np.array(resets), np.array(edge)


def compare_score(model, values, lengths, expected):
    actual = models.score_model(model, values, lengths)
    np.testing.assert_allclose(actual.sequence_log_likelihoods, expected[0], atol=5e-10, rtol=1e-13)
    np.testing.assert_allclose(actual.posterior, expected[1], atol=5e-11, rtol=1e-12)
    assert actual.states.tolist() == expected[2].tolist()


def varied_models():
    rng = Random(61021)
    for kind in ('hmm', 'gmm'):
        for k in (2, 3, 4):
            for trial in range(5):
                def probs():
                    draw = [rng.random()+0.1 for _ in range(k)]
                    return [v/sum(draw) for v in draw]
                trial_lengths = ((1, 4, 5), (3, 2, 4), (6,), (2, 1, 3), (1, 2, 2, 1))[trial]
                means = [[rng.uniform(-2, 2) for _ in range(3)] for _ in range(k)]
                v = [[rng.uniform(0.2, 2) for _ in range(3)] for _ in range(k)]
                transition = [probs() for i in range(k)] if kind == 'hmm' else None
                xs = np.array([[rng.uniform(-4, 4) for d in range(3)] for t in range(sum(trial_lengths))])
                yield models.FrozenModel(kind, means, v, probs(), transition), xs, trial_lengths


def models_check():
    assert models._accelerator() is not None
    examples = list(varied_models())
    # The only possible second state disagreeing with the best local emission is over 4,000 log units away.
    examples.append((
        models.FrozenModel('hmm', [[-80.], [80.]], [[1.], [1.3]], [1.,0.], [[0.,1.], [0.4,0.6]]),
        np.array([[-80.],[-77.],[79.],[78.],[-80.],[-79.]]), (4, 2),
    ))
    for model, xs, lengths in examples:
        expected = oracle(model, xs, lengths)
        frozen_before = json.dumps(model.to_dict(), sort_keys=True)
        compare_score(model, xs, lengths, expected)
        with patch.object(models, '_accelerator', return_value=None):
            compare_score(model, xs, lengths, expected)
        assert frozen_before == json.dumps(model.to_dict(), sort_keys=True)
    for start, xs, lengths in (examples[1], examples[16]):
        ll, post, _, resets, edges = oracle(start, xs, lengths)
        means, variances = [], []
        for s in range(start.k):
            total = fsum(post[:,s])
            means.append([fsum(p*x[d] for p, x in zip(post[:,s], xs))/total for d in range(xs.shape[1])])
            variances.append([fsum(p*(x[d]-means[s][d])**2 for p,x in zip(post[:,s],xs))/total
                              for d in range(xs.shape[1])])
        initial = np.mean(resets if start.kind == 'hmm' else post, axis=0)
        transitions = [row/fsum(row) for row in edges] if start.kind == 'hmm' else None
        expected_update = models.FrozenModel(start.kind, means, variances, initial, transitions)
        expected_after = fsum(oracle(expected_update, xs, lengths)[0])
        with patch.object(models, '_initial_model', return_value=start):
            actual = models.fit_candidate(start.kind, start.k, xs, lengths, 18, max_iter=1)
        assert (actual.iterations, actual.usable, actual.reason) == (1, False, 'iteration_limit')
        for field in ('initial', 'means', 'variances', 'transition'):
            if getattr(expected_update, field) is None:
                assert getattr(actual.model, field) is None
            else:
                np.testing.assert_allclose(getattr(actual.model, field), getattr(expected_update, field), atol=2e-11)
        np.testing.assert_allclose(actual.trace, (fsum(ll), expected_after), atol=2e-11)
    for kind in ('hmm', 'gmm'):
        try:
            models.fit_candidate(kind, 2, np.zeros((200_001, 2)), (200_001,), 4)
        except ValueError as exc:
            assert '200,000' in str(exc)
        else:
            raise AssertionError('200,001-emission fit allowed')
    assert models._trace_status([-100., -99.9999, -99.9998, -99.9997], 100, 3, 150) == 'converged'
    assert models._trace_status([-100., -100.00001], 100, 1, 150) == 'likelihood_decrease'
    return dict(enumerated_cases=len(examples), scoring_backends=['hmmlearn native including log fallback', 'numpy'],
                exact_em_updates=2, fit_caps_checked=2, model_unchanged_after_scoring=True)


def raw_block(funding, n, start, invalid_at=None):
    stakes = [Decimal((j % 5)+1) for j in range(n)]
    if invalid_at is not None:
        stakes[invalid_at] = Decimal('1e1000')
    payout = [stake + Decimal((j % 3)-1) for j, stake in enumerate(stakes)]
    pos = np.arange(start,start+n)
    ns = np.array([((j+1)//2)*10**9 for j in range(n)], dtype=np.int64)
    annotations = np.zeros((n,len(ANNOTATION_FIELDS)), dtype=np.int64)
    annotations[:,0] = np.arange(n) % 3
    return RawBlock(funding, tuple(stakes), tuple(payout), pos, pos*3+5, ns, annotations)


def preparatory_check():
    a = AccountSequences('a', 'XTS', ('p1',0), 36, Decimal('5'), (
        raw_block('REAL', 16, 0, 7), raw_block('BONUS', 8, 18), raw_block('MIXED', 2, 30)))
    peers = [
        AccountSequences(str(i), 'XTS', ('p1',0), 0, Decimal(v), ())
        for i,v in enumerate((100,4,150,8,13))
    ]
    b = AccountSequences('b', 'UND', ('p1',0), 11, Decimal('1'), (raw_block('REAL', 11, 0),))
    scales = fit_currency_scales([a,*peers,b])
    assert scales == {'XTS': Decimal('10.5')}
    batch = build_batch([a, b], scales)
    assert batch.lengths == (6, 7, 7), batch.lengths
    assert [row.round_positions.tolist() for row in batch.sequences] == [
        list(range(1,7)),list(range(9,16)),list(range(19,26))]
    expected = np.array([
        [log1p(float(block.stakes[j]/scales['XTS'])), asinh(float((block.payouts[j]-block.stakes[j])/scales['XTS'])),
         log1p(int(block.time_ns[j]-block.time_ns[j-1])/10**9)]
        for block, js in zip([a.blocks[0], a.blocks[0], a.blocks[1]], [range(1,7),range(9,16),range(1,8)])
        for j in js
    ])
    np.testing.assert_allclose(batch.X, expected, atol=1e-14, rtol=1e-14)
    assert batch.coverage['a']['unscorable_rounds'] == 1 and batch.coverage['a']['warmup_rounds'] == 4
    assert batch.coverage['b']['unsupported_currency_rounds'] == 11
    scaler = fit_scaler(batch)
    def quantile(v, p):
        v = sorted(v)
        at = (len(v)-1)*p
        end = int(at)
        return v[end]+(v[end+1]-v[end])*(at-end)
    adjusted = []
    for values in expected.T:
        center = median(values)
        scale = (quantile(values,.75)-quantile(values,.25)) or 1
        adjusted.append([(v-center)/scale for v in values])
    np.testing.assert_allclose(apply_scaler(batch,scaler).X,np.array(adjusted).T,atol=1e-14)
    return dict(money_calibration_rounds=len(expected), modeled_fragments=len(batch.sequences),
                uncrossed_invalid_rounds=1, unsupported_currency_rounds=11)


def ordered_id(row):
    return (row.key, row.funding, int(row.source_positions[0]), int(row.source_positions[-1]))


def digest(obj):
    return sha256(json.dumps(obj,separators=(',',':')).encode()).hexdigest()


def sampling_check():
    accounts = []
    for key, currency, sizes in (('x','XTS',(6,7,8,30)),('y','XTS',(5,8,9,10)),('z','XUA',(5,6,13,6))):
        blocks = tuple(raw_block('REAL' if i%2==0 else 'BONUS', size+1, i*50) for i,size in enumerate(sizes))
        accounts.append(AccountSequences(key,currency,('p1',0),200,Decimal(1),blocks))
    whole = build_batch(accounts, {'XTS':Decimal(1),'XUA':Decimal(1)})
    identity = [ordered_id(row) for row in whole.sequences]
    namespace = 'f4-fit-whole-sequence-v1'
    sizes = dict(zip(identity, whole.lengths))
    for limit in [1,7,15,24,38,55,83,100,110,115,200_000]:
        sampled, stats = sample_fit_batch(whole, accounts, limit)
        by_account = {a.key: [s for s in identity if s[0]==a.key] for a in accounts}
        account_order = sorted(by_account,key=lambda key:digest([namespace,'account',key]))
        expected, remaining = set(), limit
        if sum(sizes.values()) <= remaining:
            expected = set(identity)
            remaining -= sum(sizes.values())
        while True:
            old_remaining = remaining
            for a in account_order:
                options = [s for s in by_account[a] if s not in expected and sizes[s] <= remaining]
                if options:
                    chosen = min(options,key=lambda s:digest([namespace,'sequence',s]))
                    expected.add(chosen)
                    remaining -= sizes[chosen]
            if old_remaining == remaining:
                break
        assert [ordered_id(row) for row in sampled.sequences] == [row for row in identity if row in expected]
        assert sum(sampled.lengths) == limit-remaining
        assert stats['selection_sha256'] == digest([namespace, sorted(expected)])
        for field, keyer in (
            ('by_observation', lambda i:i[0]), ('by_currency', lambda i:'XUA' if i[0]=='z' else 'XTS'),
            ('by_funding',lambda i:i[1]),('by_sequence_length',lambda i:str(sizes[i])),
        ):
            assert all(row['retained_rounds'] == sum(sizes[s] for s in expected if keyer(s)==key)
                       for key,row in stats[field].items())
        for seq in sampled.sequences:
            old = whole.sequences[identity.index(ordered_id(seq))]
            assert seq is old
    return dict(synthetic_caps=10, real_fit_attempts=0)


def output_check():
    a = AccountSequences('parent','XTS',('p1',0),30,Decimal(1),(
        raw_block('BONUS',6,0),raw_block('REAL',7,14)))
    b = AccountSequences('blank','UND',('p1',0),0,None,())
    batch = build_batch((a,b), {'XTS':Decimal(1)})
    assert batch.lengths == (5,6)
    paths = [[1,1,0,0,1], [0,1,0,0,0,0]]
    flat = [s for path in paths for s in path]
    post = np.array([[.75,.25] if s==0 else [.1,.9] for s in flat])
    model = models.FrozenModel('hmm', [[0.,0.,0.],[1.,1.,1.]], [[1.]*3]*2, [.6,.4], [[.7,.3],[.1,.9]])
    inference = models.Inference(np.array([-15.,-8.]),post,np.array(flat))
    with TemporaryDirectory(prefix='f4-features-oracle-') as scratch:
        target = Path(scratch)
        write_features(target, (a,b), batch, inference, model)
        with (target/'observation_features.csv').open() as handle:
            score, empty = csv.DictReader(handle)
        with (target/'feature_coverage.csv').open() as handle:
            scored_cov, empty_cov = csv.DictReader(handle)
        profiles = json.loads((target/'state_profiles.json').read_text())
    assert all(that == '' for key,that in empty.items() if key != 'observation_id')
    assert scored_cov == {'observation_id':'parent','modeled_rounds':'11','within_fragment_edges':'9','final_round_offset':'9'}
    assert empty_cov == {'observation_id':'blank','modeled_rounds':'0','within_fragment_edges':'0','final_round_offset':''}
    expected = {
        'switch_rate':4/9,'mean_posterior_entropy':-fsum(p*log(p) for row in post for p in row)/11,
        'log_likelihood_per_round':-23/11,
        'state_1_occupancy':(7*.75+4*.1)/11,'state_2_occupancy':(7*.25+4*.9)/11,
        'state_1_final_probability':.75,'state_2_final_probability':.25,
        'state_1_dwell_runs':3,'state_2_dwell_runs':3,
        'state_1_dwell_mean_rounds':7/3,'state_2_dwell_mean_rounds':4/3,
        'state_1_complete_dwell_mean_rounds':2,'state_2_complete_dwell_mean_rounds':1,
        'state_1_left_censored_runs':1,'state_1_right_censored_runs':1,
        'state_2_left_censored_runs':1,'state_2_right_censored_runs':1,
        'state_1_to_1':4/6,'state_1_to_2':2/6,'state_2_to_1':2/3,'state_2_to_2':1/3,
    }
    for name, val in expected.items():
        actual=float(score['f4__'+name])
        assert abs(actual-val)<3e-15,(name,actual,val)
    source_annotations = [j%3 for j in (1,2,3,4,5,1,2,3,4,5,6)]
    for i, row in enumerate(profiles):
        assert row['decoded_rounds'] == flat.count(i)
        assert row['observed_financial_annotations_by_decoded_round'][ANNOTATION_FIELDS[0]] == sum(
            value for value, state in zip(source_annotations, flat) if state == i
        )
    return dict(manual_feature_checks=len(expected), unscoreable_observations=1, fragments=2, edge_count=9)


def selection_check():
    keys=list(runner.MODEL_GRID)
    folded = {(kind,states): [dict(stable=True, starts=[])]*3 for kind,states in keys}
    # Choose K=2 inside the K=3 one-SE region; stable K>=2 must clear matched comparator under identical geometry.
    vectors = {
        ('hmm',1): [-3.,-3.1,-3.2],('hmm',2):[-2.,-1.8,-1.9],('hmm',3):[-2.,-1.7,-1.8],
        ('hmm',4):[-2.1,-2.3,-1.9],('gmm',2):[-2.1,-2.0,-2.2],
        ('gmm',3):[-2.05,-2.08,-2.3],('gmm',4):[-2.2,-2.4,-2.5],
    }
    def run(vecs):
        return runner._choose(
            {runner._model_name(*k):r for k,r in folded.items()},
            {runner._model_name(*k):[{str(i):{'modeled_rounds':n,'log_likelihood':s*n,'log_likelihood_per_round':s}}
                                      for i,(s,n) in enumerate(zip(v,[2,8,33]))] for k,v in vecs.items()},
        )
    scores, result = run(vectors)
    assert result['best_stable_states'] == 3 and result['one_se_choice']==result['selected_states']==2,result
    matched_name = runner._model_name('hmm',2)
    gain = scores[matched_name]['matched_gmm_gain']
    differences = [a-b for a,b in zip(vectors[('hmm',2)],vectors[('gmm',2)])]
    direct = fsum(differences)/3-stdev(differences)/3**.5
    assert abs(gain['gain_minus_one_se']-direct)<1e-15 and gain['passes']
    weak = vectors | {('gmm',2):[-1.6,-2.,-2.1]}
    assert run(weak)[1]['reason']=='no_positive_paired_gain_after_one_se'
    one_state = vectors | {('hmm',1):[-2.,-1.9,-1.8]}
    assert run(one_state)[1]['reason']=='one_state_within_one_se'
    folded[('gmm',2)].append(dict(stable=False,starts=[]))
    assert run(vectors)[1]['reason']=='matched_gmm_not_stable'
    return dict(selection_scenarios=4)


if __name__ == '__main__':
    checks = [(k, fn) for k,fn in (
        ('matching_and_fitting', models_check), ('preparation', preparatory_check),
        ('sampling', sampling_check), ('observation_outputs', output_check),
        ('selection', selection_check),
    )]
    results={}
    for name, check in checks:
        results[name]=check()
        print(name, 'ok')
    (Path(__file__).parent/'synthetic_audit.json').write_text(json.dumps(results, indent=2) + '\n')
