"""Print Table 1 from the paired C11 trace counts. Requires NumPy."""
import csv
import gzip
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

DATA = Path(__file__).resolve().parents[2] / 'evidence' / 'replay'
STAGGERED = ('staggered_ack',)
REGIMES = [
    *((STAGGERED, 2, load, None) for load in (55, 85, 110, None)),
    *((STAGGERED, 4, None, pattern) for pattern in ('burst', 'staggered')),
    (STAGGERED, 8, None, None),
    *((('unconfirmed',), slots, None, None) for slots in (2, 4, 8)),
    (('prompt',), 2, None, None),
    (('clean',), 2, None, None),
    (('clean', 'prompt'), 8, None, None),
]


def summarize(rows, regimes, slots, load, pattern):
    pairs = defaultdict(dict)
    for row in rows:
        if int(row['slots']) != slots or row['confirmation'] not in regimes:
            continue
        if load and int(row['load']) != load:
            continue
        if pattern and row['pattern'] != pattern:
            continue
        assert int(row['arrivals']) == 120
        pairs[row['case_id']][row['policy']] = (int(row['ot']), int(row['cot']))
    lease, domain = [
        np.array([pairs[k][policy] for k in sorted(pairs)])
        for policy in ('lease_hold', 'domain_drain')
    ]
    saved = lease - domain
    pct_gain = saved[:, 1] / 1.2
    rng = np.random.default_rng(3777)
    boot = rng.choice(pct_gain, size=(2000, len(pairs))).mean(axis=1)
    bounds = np.quantile(boot, [0.025, 0.975])
    return (len(pairs), *(lease.mean(axis=0) / 1.2), *(domain.mean(axis=0) / 1.2),
            pct_gain.mean(), *bounds, *saved.mean(axis=0))


def main():
    writer = csv.writer(sys.stdout)
    writer.writerow(('host', 'regime', 'slots', 'load', 'pattern', 'pairs', 'pl_ot',
                     'pl_cot', 'dd_ot', 'dd_cot', 'delta_cot_pp', 'lo', 'hi',
                     'saved_ot', 'saved_cot'))
    for host in ('A', 'B'):
        with gzip.open(DATA / f'table1_{host}.csv.gz', 'rt') as stream:
            rows = list(csv.DictReader(stream))
        for regimes, slots, load, pattern in REGIMES:
            stats = summarize(rows, regimes, slots, load, pattern)
            writer.writerow((host, '/'.join(regimes), slots, load or 'all',
                             pattern or 'all', *stats))


if __name__ == '__main__':
    main()
