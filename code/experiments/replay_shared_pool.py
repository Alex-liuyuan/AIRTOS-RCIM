"""Replay the Table 2 shared pools using the archived Profile B requests."""
import csv
import gzip
import json
from collections import defaultdict
from pathlib import Path

from run_capacity_and_contract import simulate

DATA = Path(__file__).resolve().parents[2] / 'evidence' / 'replay'


def main():
    requests = defaultdict(list)
    with gzip.open(DATA / 'requests.csv.gz', 'rt') as stream:
        for r in csv.DictReader(stream):
            trace = requests[r['trace_id']]
            assert len(trace) == int(r['request'])
            trace.append((float(r['arrival_ms']), float(r['deadline_ms']),
                          float(r['service_ms']), bool(int(r['correct']))))
    with (DATA / 'policy_traces.csv').open() as stream:
        observed = {(r['trace_id'], r['policy']): float(r['delivered_percent'])
                    for r in csv.DictReader(stream)}
    copy_cost = json.loads((DATA / 'copy_cost_summary.json').read_text())
    copy_ms = next(r['ns']['p50'] for r in copy_cost if r['bytes'] == 6220800) / 1e6
    rows = []
    for name, trace in requests.items():
        cameras = int(name.split('_')[0][1:])
        faults = cameras // 2
        assert len(trace) == 120
        times = [100 + 1000 * i / (faults - 1) for i in range(faults)]
        channel = [t for t in times for _ in range(2)]
        domain = [max(times)] * cameras
        split = [ack for t in times for ack in (20, t)]
        unmap = [min(t, 100 + (i + 1) * 0.05) for i, t in enumerate(channel)]
        copied = [(a, d, c + copy_ms, ok) for a, d, c, ok in trace]
        configs = [
            ('domain', trace, domain, cameras),
            ('per_channel', trace, channel, cameras),
            ('split_each', trace, split, cameras),
            ('split_one_only', trace, [20] + channel[1:], cameras),
            ('unmap_100', trace, unmap, cameras),
            ('domain_plus2', trace, domain, cameras + 2),
            ('protected_copy', copied, [], cameras),
            ('clean', trace, [], cameras),
            ('no_reset', trace, [max(d for _, d, _, _ in trace) + 1] * cameras, cameras),
        ]
        for delay in (100, 250, 500, 1000, 2000):
            configs.append((f'reset_{delay}', trace, [delay] * cameras, cameras))
        for policy, work, acks, capacity in configs:
            pct = simulate(work, acks, capacity, False)
            archived = 'per_lease' if policy == 'per_channel' else policy
            if (name, archived) in observed:
                assert abs(pct - observed[name, archived]) < 1e-9
            rows.append((name, cameras, policy, len(work), round(pct * len(work) / 100)))
    assert len(requests) == 200 and len(rows) == 2800
    with (DATA / 'shared_pool_counts.csv').open('w', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(('trace_id', 'cameras', 'policy', 'arrivals', 'correct_on_time'))
        writer.writerows(rows)


if __name__ == '__main__':
    main()
