from itertools import permutations
from hashlib import sha256
from math import fsum, log, isclose
from pathlib import Path
import json
import sys


def match(bundle):
    data=json.loads((bundle/'discovery_comparison.json').read_bytes())
    aligned=0
    mismatches=[]
    for name, record in data.items():
        for fold in record['folds']:
            winner=fold['winner_parameters']
            ref=[row+[log(v) for v in variances] for row,variances in zip(winner['means'],winner['variances'])]
            k=len(ref)
            for fit in fold['validation_support_by_start']:
                p=fit['aligned_parameters']
                vectors=[row+[log(v) for v in variances] for row,variances in zip(p['means'],p['variances'])]
                def cost(order):
                    return fsum((a-b)**2 for i,j in enumerate(order) for a,b in zip(ref[i],vectors[j]))
                chosen=cost(range(k))
                best=min(map(cost,permutations(range(k))))
                if not isclose(chosen,best,abs_tol=1e-10):
                    mismatches.append((name,fold['fold'],fit['seed'],chosen,best))
                aligned+=1
    assert not mismatches,mismatches
    evidence={
        'alignment_references_verified':aligned,
        'comparison_sha256':sha256((bundle/'discovery_comparison.json').read_bytes()).hexdigest(),
        'method':'Exhaustive alternative assignments of exported mean and log variance vectors',
    }
    print(json.dumps(evidence,indent=2))
    (Path(__file__).parent/'alignment_audit.json').write_text(json.dumps(evidence,indent=2)+'\n')

if __name__=='__main__':
    match(Path(sys.argv[1]))
