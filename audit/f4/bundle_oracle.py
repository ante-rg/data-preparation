"""Independent bounded F4 artifact audit. Reads frozen parameters and never fits."""
import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal, localcontext
from hashlib import sha256
from itertools import combinations
import csv
import io
import json
import math
from pathlib import Path
from statistics import fmean, median, stdev
import sys

import numpy as np
from preflight_oracle import BASELINE, RAW, META, KNOWN, BARRIERS, FUNDS, COUNTS, utc_ns, fiscal_key, rows


@dataclass
class Frag:
    key: str
    currency: str
    funding: str
    source_start: int
    source_end: int
    X: np.ndarray
    positions: list
    annotations: list

    @property
    def identity(self):
        return (self.key, self.funding, self.source_start, self.source_end)


def dig(p):
    return sha256(p.read_bytes()).hexdigest()


def isclose(got, expected, tol=2e-8):
    if got is None or expected is None:
        assert got == expected, (got, expected)
    else:
        assert math.isclose(got, expected, rel_tol=tol, abs_tol=tol), (got, expected)


def opened(path):
    return json.loads(path.read_bytes())


def mean_se(data):
    return stdev(data) / math.sqrt(len(data))


def static_bundle(bundle):
    summary, provenance = (opened(bundle / name) for name in ('summary.json','provenance.json'))
    assert provenance['baseline_provenance_sha256'] == dig(BASELINE/'provenance.json')
    actual = {p.name:dig(p) for p in bundle.iterdir() if p.name != 'provenance.json'}
    assert actual == provenance['artifacts_sha256']
    for name, digest in provenance['source_code_sha256'].items():
        assert dig(Path('src/gambling_research') / name) == digest, name
    for name, digest in META['artifacts_sha256'].items():
        assert dig(BASELINE / name) == digest, name
    other = {}
    f3v2 = BASELINE.parent / 'f3_v2'
    manifest = opened(f3v2/'provenance.json')
    for name, digest in manifest['artifacts_sha256'].items():
        assert dig(f3v2/name) == digest, name
    other['f3_v2_verified_files'] = len(manifest['artifacts_sha256'])
    other['f3_v1_verified_files'] = len(META['artifacts_sha256'])
    assert 0 < provenance['performance']['cpu_seconds'] <= 7200
    assert 0 < provenance['performance']['peak_rss_bytes'] <= 2*1024**3
    assert summary['profile']['status']=='profiled'
    assert (summary['planned_discovery_accounts'],summary['planned_application_accounts'])==(192,48)
    assert summary['subsampling_authorized'] and summary['subsampling_used']
    assert summary['fit_executed'] and summary['max_planned_fit_emissions']<=200_000
    return summary, provenance, other


def frozen_panels(bundle):
    splits={r['observation_id']:r['split'] for r in rows(BASELINE/'split_assignments.csv')}
    source={r['observation_id']:r for r in rows(BASELINE/'observation_index.csv') if float(r['session_gap_minutes'])==30}
    currency_paths={
        (pkg,r['player_id']):(f"{pkg}/{r['file']}",r['currency'])
        for pkg in ('p1','p2') for r in rows(RAW/pkg/'account_currency.csv')
    }
    computed=[]
    groups=defaultdict(list)
    identity={}
    for key,orig in source.items():
        pkg=orig['source_package']
        raw_key,currency=currency_paths[pkg,orig['player_id']]
        assert currency==orig['currency']
        band=META['panel']['size_bytes_band_by_selected_input'][raw_key]
        split=splits[key]
        identity[key]=(raw_key,currency,int(orig['observed_round_count']))
        computed.append((key,split,pkg,str(band),currency,'30'))
        if split=='discovery':
            groups[pkg,band].append(key)
    real=[tuple(r[k] for k in ('observation_id','split','source_package','size_band','currency','session_gap_minutes'))
          for r in rows(bundle/'observation_index.csv')]
    assert len(real)==len(set(real))==240 and set(real)==set(computed)
    order=[]
    for g in sorted(groups):
        order.extend(sorted(groups[g],key=lambda k:(sha256(f'f4-discovery-fold-v1:{k}'.encode()).hexdigest(), k)))
    folds={k:f'fold_{(i%3)+1}' for i,k in enumerate(order)}
    actual={r['observation_id']:f"fold_{r['fold']}" for r in rows(bundle/'discovery_folds.csv')}
    assert folds==actual and Counter(actual.values())==dict.fromkeys(('fold_1','fold_2','fold_3'),64)
    return identity,folds


def raw_blocks(link):
    raw_key, currency, expected_count=link
    raw=(RAW/raw_key).read_bytes()
    assert sha256(raw).hexdigest()==META['raw_input_sha256'][raw_key]
    fragment, blocks, stakes = [], [], []
    prev_source_order=prev_time=prev_funding=None
    broken=True
    pending=Counter()
    for record,r in enumerate(csv.DictReader(io.StringIO(raw.decode('utf-8-sig'),newline='')),2):
        event=r['event_type']
        order=int(r['event_order'])
        broken |= (prev_source_order is not None and order!=prev_source_order+1) or event in BARRIERS or event not in KNOWN or event.startswith('GameAction:')
        prev_source_order=order
        if event != 'ROUND':
            key=fiscal_key(event,r['amount'],r['win_amount'])
            if key:
                pending[key]+=1
            continue
        stake=Decimal(r['bet_amount'])
        payout=Decimal(r['win_amount'])
        assert 0<=stake<=Decimal('1e100') and 0<=payout<=Decimal('1e100')
        assert stake==0 or stake>=Decimal('.01')
        stakes.append(stake)
        at=utc_ns(r['timestamp'])
        funding=r['funding_source']
        if broken or prev_funding!=funding or at-prev_time>1_800_000_000_000:
            if fragment:
                blocks.append((prev_funding, fragment))
            fragment=[]
        fragment.append((record, at, stake, payout,len(stakes)-1,pending if fragment else Counter()))
        pending=Counter()
        broken=False
        prev_time,prev_funding=at,funding
    if fragment:
        blocks.append((prev_funding,fragment))
    assert len(stakes)==expected_count
    positives=[s for s in stakes if s>0]
    with localcontext() as ctx:
        ctx.prec=34
        center=median(positives) if positives else None
    return center,blocks


def transform_calibration(raw_history, keys, identity):
    by_currency=defaultdict(list)
    for key in keys:
        currency=identity[key][1]
        if currency and currency.upper()!='UNKNOWN' and raw_history[key][0] is not None:
            by_currency[currency].append(raw_history[key][0])
    with localcontext() as ctx:
        ctx.prec=34
        return {c:median(values) for c,values in by_currency.items() if len(values)>=5}


def eligible_sequences(keys, scales, identity, payload):
    frags=[]
    for k in keys:
        currency=identity[k][1]
        if currency not in scales:
            continue
        for funding, block in payload[k][1]:
            if len(block)<6:
                continue
            with localcontext() as ctx:
                ctx.prec=34
                values=np.array([
                    (float(stake/scales[currency]),float((payout-stake)/scales[currency]),(at-prev_t)/1e9)
                    for (_,prev_t,*_), (_,at,stake,payout,*_) in zip(block[:-1],block[1:])
                ])
            values[:,0]=np.log1p(values[:,0])
            values[:,1]=np.arcsinh(values[:,1])
            values[:,2]=np.log1p(values[:,2])
            frags.append(Frag(k,currency,funding,block[1][0],block[-1][0],values,
                              [r[4] for r in block[1:]],[r[5] for r in block[1:]]))
    return frags


def sample_oracle(frags,limit):
    namespace='f4-fit-whole-sequence-v1'
    def hash_value(o):
        return sha256(json.dumps(o,separators=(',',':')).encode()).hexdigest()
    lengths={f.identity:len(f.X) for f in frags}
    assert len(lengths)==len(frags)
    ranking=defaultdict(list)
    for f in frags:
        ranking[f.key].append((hash_value([namespace,'sequence',f.identity]),f.identity))
    order=sorted(ranking,key=lambda k:hash_value([namespace,'account',k]))
    sorted_ranks={k:iter(sorted(v,reverse=True)) for k,v in ranking.items()}
    # A cursor skips whole sequences that no longer fit. It never reorders a kept sequence.
    current={k:list(v) for k,v in sorted_ranks.items()}
    taken=set()
    while True:
        before=limit
        for k in order:
            while current[k]:
                _,identity=current[k].pop()
                n=lengths[identity]
                if n<=limit:
                    taken.add(identity)
                    limit-=n
                    break
        if limit==before:
            break
    assert not any(n<=limit for k,n in lengths.items() if k not in taken)
    return [f for f in frags if f.identity in taken],hash_value([namespace,sorted(taken)])


def sample_summary(expected, keep, candidate):
    get={
        'by_observation':lambda f:f.key,'by_currency':lambda f:f.currency,
        'by_funding':lambda f:f.funding,'by_sequence_length':lambda f:str(len(f.X)),
    }
    for name,cat in get.items():
        available_rounds=Counter()
        taken_rounds=Counter()
        available_sequences=Counter()
        taken_sequences=Counter()
        for f in expected:
            available_sequences[cat(f)]+=1
            available_rounds[cat(f)]+=len(f.X)
        for f in keep:
            taken_sequences[cat(f)]+=1
            taken_rounds[cat(f)]+=len(f.X)
        assert available_rounds.keys() <= candidate[name].keys()
        for key,r in candidate[name].items():
            assert (r['available_rounds'],r['retained_rounds'])==(available_rounds[key],taken_rounds[key]), (name,r)
            assert (r['available_sequences'],r['retained_sequences'])==(available_sequences[key],taken_sequences[key]), (name,r)


def traces_and_coverage(records,k,kind,n,cap=150,dimensions=3):
    planned=[47] if k==1 or cap==10 else [47,103,211,389,701]
    assert [s['seed'] for s in records]==planned
    kept=[]
    for start in records:
        trace=start['train_log_likelihood_trace']
        i=start['iterations']
        assert 0<=i<=cap
        assert all(v is not None and math.isfinite(v) for v in trace)
        if not trace:
            assert not start['usable'] and start['reason'] in ('invalid_parameters','nonfinite_likelihood')
            continue
        gains=[(b-a)/n for a,b in zip(trace[:-1],trace[1:])]
        if start['reason'] in ('closed_form','converged','iteration_limit','likelihood_decrease'):
            assert len(trace)==i+1 and trace[-1]==start['train_log_likelihood']
        if start['usable']:
            assert start['reason'] in ('closed_form','converged')
            if k==1:
                assert i==0 and start['reason']=='closed_form'
            else:
                assert i>=3 and all(-1e-9<=g<=1e-5 for g in gains[-3:])
            assert all(g>=-1e-9 for g in gains)
            p=2*k*dimensions+k-1+(k*(k-1) if kind=='hmm' else 0)
            isclose(start['train_bic'],p*math.log(n)-2*trace[-1])
            kept.append(start)
        else:
            assert start['train_bic'] is None
            if start['reason']=='iteration_limit':
                assert i==cap and not all(-1e-9<=g<=1e-5 for g in gains[-3:])
            if start['reason']=='likelihood_decrease':
                assert gains[-1]<-1e-9
    return kept


def independent_inference(params, frags, center, scale, *, complete=True, return_rows=False):
    # Group fragments by length and process them in lockstep. No production imports.
    means=np.array(params['means'])
    variances=np.array(params['variances'])
    weights=np.array(params['initial'])
    trans=np.array(params['transition']) if params['kind']=='hmm' else None
    k=len(means)
    assert all(np.isfinite(a).all() for a in (means,variances,weights)) and (variances>=1e-6).all()
    assert math.isclose(weights.sum(),1,abs_tol=1e-12)
    if trans is not None:
        assert np.allclose(trans.sum(axis=1),1,rtol=0,atol=1e-12)
    mattypes=defaultdict(list)
    for i,f in enumerate(frags):
        mattypes[len(f.X)].append((i,f))
    lls=np.empty(len(frags))
    all_paths=[None]*len(frags)
    all_post=[None]*len(frags) if return_rows else None
    all_masses=np.zeros(k)
    count=0
    decoders=[set() for _ in range(k)]
    with np.errstate(divide='ignore'):
        lw=np.log(weights)
        lt=np.log(trans) if trans is not None else None
    for n,group in mattypes.items():
        scene=np.array([(f.X-center)/scale for _,f in group])
        density=np.array([
            -.5*(np.log(2*np.pi*v)+(scene-m)**2/v).sum(axis=2)
            for m,v in zip(means,variances)
        ]).transpose(1,2,0)
        if params['kind']=='gmm' or k==1:
            log_joint=density+lw
            z=np.logaddexp.reduce(log_joint,axis=-1)
            ll=z.sum(axis=1)
            if complete:
                post=np.exp(log_joint-z[...,None])
                decoded=log_joint.argmax(axis=-1)
        else:
            if complete:
                fwd=np.empty(density.shape)
            p=density[:,0]+lw
            if complete:
                fwd[:,0]=p
                path_score=p.copy()
                pointers=np.empty(density.shape,dtype=np.int8)
            for t in range(1,n):
                p=density[:,t]+np.logaddexp.reduce(p[:,:,None]+lt, axis=1)
                if complete:
                    fwd[:,t]=p
                    best=path_score[:,:,None]+lt
                    path_score=density[:,t]+best.max(axis=1)
                    pointers[:,t]=k-1-best[:,::-1].argmax(axis=1)
            ll=np.logaddexp.reduce(p,axis=-1)
            if complete:
                bwd=np.zeros(density.shape)
                decoded=np.empty((len(group),n),np.int8)
                decoded[:,-1]=path_score.argmax(axis=1)
                for t in range(n-2,-1,-1):
                    bwd[:,t]=np.logaddexp.reduce(lt+(density[:,t+1]+bwd[:,t+1])[:,None,:],axis=2)
                    decoded[:,t]=pointers[np.arange(len(group)),t+1,decoded[:,t+1]]
                joint=fwd+bwd
                post=np.exp(joint-np.logaddexp.reduce(joint,axis=-1)[...,None])
        for j,(i,f) in enumerate(group):
            lls[i]=ll[j]
            if complete:
                p=decoded[j]
                all_paths[i]=p
                if return_rows:
                    all_post[i]=post[j]
                for s in np.unique(p):
                    decoders[s].add(f.key)
        if complete:
            all_masses+=post.sum(axis=(0,1))
        count+=n*len(group)
    sums=defaultdict(float)
    sizes=Counter()
    for f,llf in zip(frags,lls):
        sums[f.key]+=llf
        sizes[f.key]+=len(f.X)
    if complete:
        weights=all_masses/count
        base=(sums,sizes,np.concatenate(all_paths), weights,list(map(len,decoders)))
        return (*base,all_paths,all_post,lls) if return_rows else base
    return sums,sizes


def summaries(values, actual):
    n=sum(r[0] for r in values.values())
    arithmetic=[ll/c for c,ll in values.values()]
    assert actual['accounts']==len(arithmetic) and actual['modeled_rounds']==n
    if n:
        isclose(actual['account_macro_log_likelihood_per_round'], fmean(arithmetic))
        isclose(actual['account_macro_standard_error'],mean_se(arithmetic))
        pooled=math.fsum(ll for _,ll in values.values())
        isclose(actual['pooled_log_likelihood'],pooled)
        isclose(actual['pooled_log_likelihood_per_round'],pooled/n)


def paired(a,b,payload):
    assert set(a)==set(b)
    for k in a:
        assert a[k][0]==b[k][0]
    gains=[(a[k][1]-b[k][1])/a[k][0] for k in a]
    assert len(gains)==payload['accounts']
    lower=fmean(gains)-mean_se(gains)
    isclose(payload['mean_paired_gain_per_round'],fmean(gains))
    isclose(payload['paired_standard_error'],mean_se(gains))
    isclose(payload['gain_minus_one_se'],lower)
    assert payload['passes']==(lower>0)


def select_discovery(summary, comparisons):
    scores={int(name[-1]):c['validation'] for name,c in comparisons.items() if name.startswith('hmm') and c['stable']}
    selection=summary['selection']
    if not scores:
        assert selection['reason']=='no_stable_hmm'
        return
    best=max(sorted(scores),key=lambda k:scores[k]['account_macro_log_likelihood_per_round'])
    cutoff=scores[best]['account_macro_log_likelihood_per_round']-scores[best]['account_macro_standard_error']
    one=min(k for k,s in scores.items() if s['account_macro_log_likelihood_per_round']>=cutoff)
    assert (selection['best_stable_states'],selection['one_se_choice'])==(best,one)
    isclose(selection['one_se_cutoff'],cutoff)
    if one==1:
        assert selection['selected_states'] is None and selection['reason']=='one_state_within_one_se'
    elif not comparisons[f'gmm_{one}']['stable']:
        assert selection['selected_states'] is None and selection['reason']=='matched_gmm_not_stable'
    elif not comparisons[f'hmm_{one}']['matched_gmm_gain']['passes']:
        assert selection['selected_states'] is None and selection['reason']=='no_positive_paired_gain_after_one_se'
    elif summary['status']=='inconclusive_final_refit':
        assert selection['selected_states'] is None and selection['reason']=='final_refit_has_insufficient_converged_starts'
    else:
        assert selection['selected_states']==one and selection['reason']=='stable_temporal_gain'


def fold_checks(bundle, summary, identity, folds, every_seed):
    reported={}
    for row in rows(bundle/'discovery_account_scores.csv'):
        name,fold,k=(row[x] for x in ('candidate','fold','observation_id'))
        assert folds[k]==fold
        dest=reported.setdefault((name,fold),{})
        assert k not in dest
        n,ll=int(row['modeled_rounds']),float(row['log_likelihood'])
        assert n>=5
        isclose(float(row['log_likelihood_per_round']),ll/n)
        dest[k]=(n,ll)
    detail={p['partition']:p for p in opened(bundle/'fit_preflight.json')}
    trans_coverage=opened(bundle/'discovery_transforms.json')
    comparisons=opened(bundle/'discovery_comparison.json')
    for name,c in comparisons.items():
        assert len(c['folds'])==3 and c['stable']==all(f['stable'] for f in c['folds'])
        combined={key:r for (model,fold),s in reported.items() if model==name for key,r in s.items()}
        summaries(combined,c['validation'])
        k=int(name[-1])
        if k>1 and name.startswith('hmm'):
            other={key:r for (model,fold),s in reported.items() if model==f'gmm_{k}' for key,r in s.items()}
            paired(combined,other,c['matched_gmm_gain'])
    select_discovery(summary,comparisons)
    raw_history={k:raw_blocks(identity[k]) for k in folds}
    samples=[]
    replays=Counter()
    for fold in ['fold_1','fold_2','fold_3','final_discovery']:
        cal=[k for k,v in folds.items() if v!=fold]
        val=[k for k,v in folds.items() if v==fold]
        assert len(cal)==detail[fold]['fit_accounts'] and len(val)==detail[fold]['validation_accounts']
        scales=transform_calibration(raw_history,cal,identity)
        fit=eligible_sequences(cal,scales,identity,raw_history)
        retained, fingerprint=sample_oracle(fit,200_000)
        saved=detail[fold]
        assert saved['sampling']['selection_sha256']==fingerprint
        assert saved['sampling']['available_accounts']==len({f.key for f in fit})
        assert saved['sampling']['retained_accounts']==len({f.key for f in retained})
        assert len(retained)==saved['sequence_count']
        assert sum(len(f.X) for f in fit)==saved['unsampled_modeled_rounds']
        assert sum(len(f.X) for f in retained)==saved['modeled_rounds']<=200_000
        sample_summary(fit,retained,saved['sampling'])
        samples.append({
            'fold':fold,'available_rounds':saved['unsampled_modeled_rounds'],'retained_rounds':saved['modeled_rounds'],
            'retained_sequences':len(retained),'selection_sha256':fingerprint,
        })
        if not val:
            continue
        checkpoint=opened(bundle/f'discovery_{fold}_checkpoint.json')
        assert checkpoint['transform_and_coverage']==trans_coverage[fold]
        data=trans_coverage[fold]
        transform=data['transform']
        assert not transform['sensitivity'] and transform['signals']==["log_stake", "asinh_net", "log_elapsed_seconds"],transform['signals']
        assert {c:Decimal(s) for c,s in transform['currency_scales'].items()}==scales
        x=np.concatenate([f.X for f in retained])
        quantile=np.quantile(x,[.25,.5,.75],axis=0)
        center=quantile[1]
        spread=quantile[2]-quantile[0]
        scale=np.where(spread==0,1,spread)
        np.testing.assert_allclose(center,transform['center'],atol=1e-14)
        np.testing.assert_allclose(scale,transform['scale'],atol=1e-14)
        assert (spread==0).tolist()==transform['zero_iqr']
        test=eligible_sequences(val,scales,identity,raw_history)
        assert sum(len(f.X) for f in test)==data['validation_modeled_rounds']
        test_counts=Counter()
        for f in test:
            test_counts[f.key]+=len(f.X)
        for candidate,record in checkpoint['candidates'].items():
            kind,k0=candidate.split('_')
            k=int(k0)
            assert record==next(r for r in comparisons[candidate]['folds'] if r['fold']==fold)
            starts=traces_and_coverage(record['starts'],k,kind,saved['modeled_rounds'])
            by_seed={r['seed']:r for r in record['validation_support_by_start']}
            assert set(by_seed)=={r['seed'] for r in starts}
            required=1 if k==1 else 3
            enough_start=len(starts)>=required
            assert record['fit_usable_starts']==len(starts) and record['required_usable_starts']==required
            if not starts:
                assert not record['stable'] and record['reasons']==['insufficient_converged_starts']
                continue
            winner=max(starts,key=lambda row:(row['train_log_likelihood'],-row['seed']))
            assert record['winner_seed']==winner['seed']
            winner_data=by_seed[winner['seed']]
            assert winner_data['aligned_parameters']==record['winner_parameters']
            assert {n:winner_data[n] for n in ('contributing_accounts','posterior_mass')}==record['winner_support']
            agreement_items=record['pairwise_decoded_agreement']
            assert len(agreement_items)==len(starts)*(len(starts)-1)//2
            midpoint=median(r['agreement'] for r in agreement_items) if agreement_items else None
            agreement=k==1 or (midpoint is not None and midpoint>=.80)
            mass=min(winner_data['posterior_mass'])>=.01
            count=min(winner_data['contributing_accounts'])>=10
            assert record['stable']==(enough_start and agreement and mass and count)
            reasons=[]
            if not enough_start: reasons.append('insufficient_converged_starts')
            if not agreement: reasons.append('insufficient_aligned_decoded_agreement')
            if not mass: reasons.append('insufficient_validation_posterior_mass')
            if not count: reasons.append('insufficient_validation_account_support')
            assert reasons==record['reasons']
            isclose(midpoint,record['median_decoded_agreement'])
            accounts=reported[candidate,fold]
            assert {k:n for k,(n,_) in accounts.items()}==test_counts
            summaries(accounts,record['validation'])
            train_ll,train_sizes=independent_inference(winner_data['aligned_parameters'],retained,center,scale,complete=False)
            assert sum(train_sizes.values())==saved['modeled_rounds']
            isclose(math.fsum(train_ll.values()),winner['train_log_likelihood'])
            replays['independent_fit_winner_objectives']+=1
            paths={}
            for seed, data in by_seed.items():
                if not every_seed and seed!=winner['seed']:
                    continue
                vals,sizes,decoded,weights,counts=independent_inference(data['aligned_parameters'],test,center,scale)
                support=next(r for r in record['validation_by_start'] if r['seed']==seed)
                summaries({key:(sizes[key],value) for key,value in vals.items()},support)
                np.testing.assert_allclose(weights,data['posterior_mass'],rtol=2e-8,atol=2e-9)
                assert counts==data['contributing_accounts']
                paths[seed]=decoded
                replays['independent_validation_starts']+=1
                if seed==winner['seed']:
                    for key in accounts:
                        isclose(accounts[key][1],vals[key])
                    replays['winner_account_scores']+=len(accounts)
            for item in agreement_items:
                a,b=item['seeds']
                if a in paths and b in paths:
                    isclose(item['agreement'],float((paths[a]==paths[b]).mean()))
                    replays['independent_start_agreements']+=1
        print('verified',fold, flush=True)
    return samples, dict(replays), comparisons, raw_history


def verify_profile(summary, raw_history, identity, bundle):
    groups=defaultdict(list)
    for row in rows(bundle/'discovery_folds.csv'):
        groups[row['source_package'],row['size_band']].append(row['observation_id'])
    keys=[min(v,key=lambda k:sha256(f'f4-profile-v1:{k}'.encode()).hexdigest()) for v in groups.values()]
    scales=transform_calibration(raw_history,keys,identity)
    sample=eligible_sequences(keys,scales,identity,raw_history)
    p=summary['profile']
    assert p['accounts']==len(keys) and p['modeled_rounds']==sum(len(f.X) for f in sample)
    assert p['subset_sha256']==sha256('\n'.join(sorted(keys)).encode()).hexdigest()
    for kind in ('hmm','gmm'):
        traces_and_coverage([p['jobs'][kind]],4,kind,p['modeled_rounds'],cap=10)



def accountant(raw_history,k,currency,scales):
    counts={f:Counter(dict.fromkeys(COUNTS,0)) for f in FUNDS}
    for f,block in raw_history[k][1]:
        count=counts[f]
        count['eligible_rounds']+=len(block)
        count['source_blocks']+=1
        if currency not in scales:
            count['unsupported_currency_rounds']+=len(block)
            continue
        count['warmup_rounds']+=1
        if len(block)<6:
            count['short_fragments']+=1
            count['short_fragment_rounds']+=len(block)-1
            continue
        count['modeled_rounds']+=len(block)-1
        count['sequences']+=1
        for line in block[1:]:
            count.update(line[5])
    total=Counter()
    for count in counts.values():
        total.update(count)
    return dict(total,currency=currency,by_funding=counts)


def stats_for_one(blocks, n_rounds, columns, k):
    if not blocks:
        return dict.fromkeys(columns), dict(modeled_rounds=0,within_fragment_edges=0,final_round_offset=None)
    posterior=np.concatenate([b[2] for b in blocks])
    edges=Counter((int(q),int(r)) for _,states,_,_ in blocks for q,r in zip(states[:-1],states[1:]))
    defined=Counter()
    runs=defaultdict(list)
    for frag,path,post,ll in blocks:
        state,left=int(path[0]),0
        for t in range(1,len(path)+1):
            if t==len(path) or path[t]!=state:
                runs[state].append((t-left,left==0,t==len(path)))
                if t<len(path):
                    state,left=int(path[t]),t
    n_states=len(posterior)
    likelihood=math.fsum(b[3] for b in blocks)/n_states
    entropy=math.fsum(-p*math.log(p) for p in posterior.flatten() if p>0) / n_states
    edge_count=sum(edges.values())
    vals={
        'f4__log_likelihood_per_round': likelihood,
        'f4__mean_posterior_entropy': entropy,
        'f4__switch_rate':sum(n for (a,b),n in edges.items() if a!=b)/edge_count if edge_count else None,
    }
    for s in range(k):
        state=f'f4__state_{s+1}'
        all_=runs[s]
        complete=[size for size,l,r in all_ if not l and not r]
        outgoing=sum(edges[s,t] for t in range(k))
        vals.update({
            f'{state}_occupancy':posterior[:,s].mean(),
            f'{state}_final_probability':posterior[-1,s],
            f'{state}_dwell_runs':len(all_),
            f'{state}_dwell_mean_rounds':fmean(n for n,*_ in all_) if all_ else None,
            f'{state}_complete_dwell_mean_rounds':fmean(complete) if complete else None,
            f'{state}_left_censored_runs':sum(l for _,l,_ in all_),
            f'{state}_right_censored_runs':sum(r for _,_,r in all_),
        })
        for t in range(k):
            vals[f'{state}_to_{t+1}']=edges[s,t]/outgoing if outgoing else None
    assert set(vals)==set(columns)
    return vals,dict(modeled_rounds=n_states,within_fragment_edges=edge_count,
                     final_round_offset=n_rounds-1-blocks[-1][0].positions[-1])


def app_checks(bundle,summary,provenance,identity,folds,raw_history):
    applicable={'application_coverage.json','application_account_scores.csv','observation_features.csv',
                'feature_coverage.csv','feature_dictionary.json','state_profiles.json','frozen_models.json'}
    if summary['status'].startswith('inconclusive'):
        assert summary['application'] is None and applicable.isdisjoint(provenance['artifacts_sha256'])
        return dict(application_scored=False, application_raw_histories_opened_by_auditor=0,
                    application_artifacts=0)
    frozen=bundle/'frozen_models.json'
    frozen_hash=dig(frozen)
    assert frozen_hash==summary['application']['frozen_sha256']==provenance['artifacts_sha256'][frozen.name]
    payload=opened(frozen)
    assert dig(frozen)==frozen_hash
    transform=payload['transform']
    k=summary['selection']['selected_states']
    assert len(payload['hmm']['means'])==len(payload['gmm']['means'])==k
    for kind in ('hmm','gmm'):
        ordering=[tuple(m+v) for m,v in zip(payload[kind]['means'],payload[kind]['variances'])]
        assert ordering==sorted(ordering)
    fit_scales=transform_calibration(raw_history,list(folds),identity)
    assert fit_scales=={c:Decimal(s) for c,s in transform['currency_scales'].items()}
    fit=eligible_sequences(list(folds),fit_scales,identity,raw_history)
    retained,_=sample_oracle(fit,200_000)
    n_fit=sum(len(r.X) for r in retained)
    x=np.concatenate([f.X for f in retained])
    quantile=np.quantile(x,[.25,.5,.75],axis=0)
    center=quantile[1]
    spread=quantile[2]-quantile[0]
    scale=np.where(spread==0,1,spread)
    np.testing.assert_allclose(center,transform['center'],atol=1e-14)
    np.testing.assert_allclose(scale,transform['scale'],atol=1e-14)
    assert (spread==0).tolist()==transform['zero_iqr']
    refits=opened(bundle/'final_refit.json')
    for kind in ('hmm','gmm'):
        refit=refits[kind]
        starts=traces_and_coverage(refit['starts'],k,kind,n_fit)
        assert len(starts)==refit['usable_starts']>=3
        winner=max(starts,key=lambda row:(row['train_log_likelihood'],-row['seed']))
        assert refit['winner_seed']==winner['seed']
        train_ll,train_sizes=independent_inference(payload[kind],retained,center,scale,complete=False)
        isclose(math.fsum(train_ll.values()),winner['train_log_likelihood'])
        assert sum(train_sizes.values())==n_fit
    assert summary['status']=='selected_and_frozen' and summary['application']['status']=='scored'
    app_keys=[key for key in identity if key not in folds]
    assert len(app_keys)==48
    raw_app={key:raw_blocks(identity[key]) for key in app_keys}
    test=eligible_sequences(app_keys,fit_scales,identity,raw_app)
    verified={key:accountant(raw_app,key,identity[key][1],fit_scales) for key in app_keys}
    assert verified==opened(bundle/'application_coverage.json')
    report=summary['application']
    assert len(app_keys)==report['accounts']
    assert sum(bool(r['modeled_rounds']) for r in verified.values())==report['accounts_with_modeled_rounds']
    scores=defaultdict(dict)
    for row in rows(bundle/'application_account_scores.csv'):
        kind,key=row['candidate'],row['observation_id']
        assert key not in scores[kind]
        scores[kind][key]=(int(row['modeled_rounds']),float(row['log_likelihood']))
        isclose(float(row['log_likelihood_per_round']),scores[kind][key][1]/scores[kind][key][0])
    paired(scores['hmm'],scores['gmm'],report['paired_gain'])
    account_outputs=defaultdict(list)
    annotations=[Counter() for _ in range(k)]
    decoded_counts=Counter()
    for kind in ('hmm','gmm'):
        values,counts,decoded,weights,support,paths,posterior,ll=independent_inference(
            payload[kind],test,center,scale,return_rows=True)
        assert values.keys()==scores[kind].keys()
        for key,value in values.items():
            assert counts[key]==scores[kind][key][0]
            isclose(value,scores[kind][key][1])
        summaries(scores[kind],report[kind])
        if kind=='hmm':
            for i,(frag,path,post,value) in enumerate(zip(test,paths,posterior,ll)):
                account_outputs[frag.key].append((frag,path,post,value))
                for s,context in zip(path,frag.annotations):
                    annotations[int(s)].update(context)
            decoded_counts.update(map(int,decoded))
            total_rounds=len(decoded)
            state_mass=weights*total_rounds
            np.testing.assert_allclose(weights,report['hmm_state_support']['posterior_mass'],atol=2e-9)
            assert support==report['hmm_state_support']['contributing_accounts']
    profiles=opened(bundle/'state_profiles.json')
    for index,profile in enumerate(profiles):
        assert profile['state']==index+1
        assert profile['emission_center_scaled_units']==payload['hmm']['means'][index]
        assert profile['emission_variance_scaled_units']==payload['hmm']['variances'][index]
        assert profile['decoded_rounds']==decoded_counts[index]
        assert profile['observed_financial_annotations_by_decoded_round']=={
            key:annotations[index][key] for key in COUNTS[9:]}
        isclose(profile['posterior_mass_rounds'],state_mass[index])
    dictionary=opened(bundle/'feature_dictionary.json')
    cols=dictionary['feature_sets']['observation_features.csv']
    assert set(cols)==dictionary['features'].keys()
    features={r['observation_id']:r for r in rows(bundle/'observation_features.csv')}
    coverage={r['observation_id']:r for r in rows(bundle/'feature_coverage.csv')}
    assert features.keys()==coverage.keys()==set(app_keys)
    checked_values=0
    checked_blanks=0
    for key in app_keys:
        expected,denoms=stats_for_one(account_outputs[key],identity[key][2],cols,k)
        for label,want in expected.items():
            if want is None:
                assert features[key][label]==''
                checked_blanks+=1
                continue
            isclose(float(features[key][label]),want)
            checked_values+=1
        for label,want in denoms.items():
            if want is None:
                assert coverage[key][label]==''
                continue
            assert int(coverage[key][label])==want
    assert dig(frozen)==frozen_hash
    return dict(application_scored=True, application_raw_histories_opened_by_auditor=len(raw_app),
                frozen_model_sha256=frozen_hash, final_fit_winner_objectives=2,
                application_observations=len(app_keys), application_account_scores=sum(map(len,scores.values())),
                app_fragments=len(test), app_modeled_rounds=total_rounds, application_cells=checked_values,
                application_blank_cells=checked_blanks, application_artifacts=len(applicable))


def main():
    args=argparse.ArgumentParser()
    args.add_argument('bundle',type=Path)
    args.add_argument('--all-starts',action='store_true')
    parsed=args.parse_args()
    bundle=parsed.bundle
    summary,provenance,files=static_bundle(bundle)
    identity,folds=frozen_panels(bundle)
    samples,replays,comparisons,raw_history=fold_checks(bundle,summary,identity,folds,parsed.all_starts)
    verify_profile(summary,raw_history,identity,bundle)
    outcome=app_checks(bundle,summary,provenance,identity,folds,raw_history)
    audit={
        'audit_disposition':'pass',
        'bundle':str(bundle),
        'summary_sha256':dig(bundle/'summary.json'),
        'provenance_sha256':dig(bundle/'provenance.json'),
        'reproduction':{'discovery_histories_sha256_verified':len(raw_history),'fit_sampling_plans':samples,**replays},
        'manifest_validation':{'f4_verified_files':len(provenance['artifacts_sha256']),
                               'source_files':len(provenance['source_code_sha256']),**files},
        'performance':provenance['performance'],
        'selection':summary['selection'],
        'experiment_status':summary['status'],
        'stable_candidates':[m for m,value in comparisons.items() if value['stable']],
        **outcome,
    }
    (Path(__file__).parent/'bundle_audit.json').write_text(json.dumps(audit,indent=2)+'\n')
    print(json.dumps(audit,indent=2))


if __name__=='__main__':
    main()
