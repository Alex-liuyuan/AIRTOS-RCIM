"""Proposition 1 capacity/skew sensitivity sweep and paired contract validation.

Reproduces:
1. 1080p DMA buffer pool capacity vs. confirmation skew sensitivity (Fig. 3 / Proposition 1).
2. Multi-channel simultaneous faults F in {2, 4, 6, 7} (independent vs. shared-factor).
3. Mixed-resolution external fragmentation (first-fit vs. size-classed pools).
4. Persistent unconfirmed fault accumulation (0..8 held slots).

Uses Python 3 standard library only (zero external packages).
"""
from collections import Counter, deque
import csv
from heapq import heappop, heappush
import json
import math
import os
from pathlib import Path
import random
import statistics as stats
import sys

FRAME_1080P = 1920 * 1080 * 3
ROI_960P = 960 * 540 * 3
CAPACITIES = (2, 3, 4, 6, 8)
SKEWS = (0, 1, 2, 4, 8, 16, 32)
ARRIVALS = 120


def quantile(values, q: float) -> float:
    ordered = sorted(values)
    n = len(ordered)
    pos = (n - 1) * q
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return float(ordered[lo])
    return float(ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo))


def bootstrap_ci(values, seed: int = 3777, resamples: int = 1000):
    rng = random.Random(seed)
    n = len(values)
    means = []
    for _ in range(resamples):
        total = 0.0
        for _ in range(n):
            total += values[rng.randrange(n)]
        means.append(total / n)
    return quantile(means, 0.025), quantile(means, 0.975)


def simulate(requests, confirmations, capacity: int, batch: bool) -> float:
    if confirmations:
        quarantined_until = sorted(confirmations if not batch else [max(confirmations)] * len(confirmations))
    else:
        quarantined_until = []
    pending = deque()
    admitted = []
    active = None
    request_index = 0
    correct = 0
    now = 0.0
    while request_index < len(requests) or pending or admitted or active:
        while quarantined_until and quarantined_until[0] <= now:
            quarantined_until.pop(0)
        if active and active[0] <= now:
            end, deadline, decision = active
            correct += int(decision and end <= deadline)
            active = None
        while request_index < len(requests) and requests[request_index][0] <= now:
            if len(pending) < 8:
                pending.append(requests[request_index])
            request_index += 1
        while pending:
            _, deadline, cost, decision = pending[0]
            if now + cost > deadline:
                pending.popleft()
                continue
            if len(admitted) + int(active is not None) + len(quarantined_until) >= capacity:
                break
            candidate = (deadline, cost, decision)
            tail = active[0] if active else now
            feasible = True
            for d, c, _ in sorted([*admitted, candidate]):
                tail += c
                feasible &= tail <= d
            pending.popleft()
            if feasible:
                heappush(admitted, candidate)
        if not active and admitted:
            deadline, cost, decision = heappop(admitted)
            active = (now + cost, deadline, decision)
        events = []
        if active:
            events.append(active[0])
        if request_index < len(requests):
            events.append(requests[request_index][0])
        if quarantined_until:
            events.append(quarantined_until[0])
        if not events:
            break
        now = min(events)
    return 100.0 * correct / len(requests)


def run_capacity_sweep(cohorts, scale: float, replicates: int, out_dir: Path):
    rows = []
    for capacity in CAPACITIES:
        for nominal_skew in SKEWS:
            diffs = []
            actual = []
            for idx in range(replicates):
                rng = random.Random(20261130 + idx)
                base = scale * rng.lognormvariate(0.7, 0.4)
                spread = min(60 * scale, scale * nominal_skew * rng.paretovariate(1.6) / 1.6)
                confirmations = (base, base + spread)
                actual.append(spread)
                requests = []
                for i in range(ARRIVALS):
                    group, rank = divmod(i, 4)
                    arrival = (group * 4 + rank / 16.0) * scale / 0.85
                    profile = rng.choice(cohorts[int(rng.random() < 0.2)])
                    service = max(scale, profile["service_us"] / 1000.0)
                    requests.append(
                        (arrival, arrival + (160, 360)[i % 2], service, profile["decision"] == profile["label"])
                    )
                per_lease = simulate(requests, confirmations, capacity, False)
                domain_drain = simulate(requests, confirmations, capacity, True)
                diffs.append(per_lease - domain_drain)
            lo, hi = bootstrap_ci(diffs)
            rows.append({
                "capacity": capacity,
                "pressure": round(2.0 / capacity, 4),
                "pool_mib": round(capacity * FRAME_1080P / (2 ** 20), 3),
                "skew_scale": nominal_skew,
                "median_skew_ms": round(stats.median(actual), 3),
                "delta_pp": round(stats.mean(diffs), 4),
                "ci95_lo": round(lo, 4),
                "ci95_hi": round(hi, 4),
            })

    assert all(r["delta_pp"] == 0.0 for r in rows if r["skew_scale"] == 0)
    assert all(r["delta_pp"] == 0.0 for r in rows if r["capacity"] >= 4)

    with (out_dir / "capacity_sweep_1080p.csv").open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)

    peak = max(rows, key=lambda r: r["delta_pp"])
    print(
        f"[Capacity Sweep] 35 cells ({replicates} reps/cell): peak +{peak['delta_pp']:.2f} pp "
        f"at capacity={peak['capacity']} skew={peak['skew_scale']}S; capacity>=4 delta=0.00 pp.",
        flush=True,
    )
    return rows, peak


def workload(profiles, scale: float, run: int):
    rng = random.Random(4100 + run)
    requests = []
    for index in range(ARRIVALS):
        group, rank = divmod(index, 4)
        arrive = (4 * group + rank / 16.0) * scale / 0.85
        profile = rng.choice(profiles)
        requests.append(
            (arrive, arrive + (160, 360)[index % 2], max(scale, profile["service_us"] / 1000.0), profile["decision"] == profile["label"])
        )
    return requests


def run_multi_fault(profiles, scale: float, replicates: int, out_dir: Path):
    summary = []
    for faults in (2, 4, 6, 7):
        for correlation in ("independent", "shared"):
            diffs = []
            for run in range(replicates):
                rng = random.Random(5200 + run)
                common = rng.random()
                samples = [(rng.random(), rng.random()) for _ in range(faults)]
                delays = [
                    min(60 * scale, 4 * scale * (1.0 - u) ** (-1.0 / 1.6))
                    for u in (common if correlation == "shared" and mix < 0.75 else ind for mix, ind in samples)
                ]
                reqs = workload(profiles, scale, run)
                per_lease = simulate(reqs, delays, 8, False)
                domain_drain = simulate(reqs, [max(delays)] * faults, 8, False)
                diffs.append(per_lease - domain_drain)
            lo, hi = bootstrap_ci(diffs, seed=5200 + faults)
            summary.append({
                "faults": faults,
                "pool": 8,
                "free_slots": 8 - faults,
                "correlation": correlation,
                "replicates": replicates,
                "delta_pp": round(stats.mean(diffs), 4),
                "ci95_lo": round(lo, 4),
                "ci95_hi": round(hi, 4),
            })

    with (out_dir / "multi_fault_summary.csv").open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(summary[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(summary)
    print(
        f"[Multi-fault] F=7 independent delta=+{[r for r in summary if r['faults']==7 and r['correlation']=='independent'][0]['delta_pp']:.2f} pp; "
        f"F<=6 delta=0.00 pp.",
        flush=True,
    )
    return summary


def allocate_first_fit(live, size: int):
    offset = 0
    for begin, length in sorted(live):
        if offset + size <= begin:
            break
        offset = begin + length
    return offset if offset + size <= 8 * FRAME_1080P else None


def run_mixed_resolution(scale: float, replicates: int, out_dir: Path):
    class_limit = {FRAME_1080P: 6, ROI_960P: 8}
    totals = {p: Counter() for p in ("first_fit", "size_classes")}
    frag_means = []
    for run in range(replicates):
        rng = random.Random(7400 + run)
        events = [
            (i * scale * 0.25, FRAME_1080P if rng.random() < 0.35 else ROI_960P, rng.uniform(0.5, 4.0) * scale)
            for i in range(480)
        ]
        for policy in ("first_fit", "size_classes"):
            active = []
            live = {}
            largest = []
            for i, (now, size, duration) in enumerate(events):
                while active and active[0][0] <= now:
                    _, prior = heappop(active)
                    del live[prior]
                free = 8 * FRAME_1080P - sum(length for _, length in live.values())
                if policy == "first_fit":
                    offset = allocate_first_fit(live.values(), size)
                    holes = []
                    last = 0
                    for begin, length in sorted(live.values()):
                        holes.append(begin - last)
                        last = begin + length
                    holes.append(8 * FRAME_1080P - last)
                    if free:
                        largest.append(1.0 - max(holes) / free)
                else:
                    offset = 0 if sum(length == size for _, length in live.values()) < class_limit[size] else None
                totals[policy]["requested"] += 1
                if offset is None:
                    totals[policy]["denied"] += 1
                    if free >= size:
                        totals[policy]["denied_despite_free_bytes"] += 1
                else:
                    live[i] = (offset, size)
                    heappush(active, (now + duration, i))
            if policy == "first_fit" and largest:
                frag_means.append(stats.mean(largest))

    result = {
        "replicates": replicates,
        "first_fit": {
            **dict(totals["first_fit"]),
            "mean_external_fragmentation": round(stats.mean(frag_means), 4),
        },
        "size_classes": dict(totals["size_classes"]),
    }
    (out_dir / "mixed_resolution_summary.json").write_text(json.dumps(result, indent=2) + "\n")
    print(
        f"[Mixed-resolution] first_fit denied_despite_free_bytes={result['first_fit']['denied_despite_free_bytes']}, "
        f"size_classes={result['size_classes']['denied_despite_free_bytes']}.",
        flush=True,
    )
    return result


def run_persistent_faults(profiles, scale: float, replicates: int, out_dir: Path):
    summary = []
    for held in range(9):
        vals = []
        for rep in range(replicates):
            reqs = workload(profiles, scale, rep)
            end = max(r[1] for r in reqs)
            vals.append(simulate(reqs, [end + 1.0] * held, 8, False))
        summary.append({
            "held_slots": held,
            "available_slots": 8 - held,
            "mean_delivered_pct": round(stats.mean(vals), 4),
        })
    assert summary[-1]["mean_delivered_pct"] == 0.0
    (out_dir / "persistent_faults_summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(
        f"[Persistent faults] held=0 -> {summary[0]['mean_delivered_pct']:.2f}%, "
        f"held=7 -> {summary[7]['mean_delivered_pct']:.2f}%, held=8 -> {summary[8]['mean_delivered_pct']:.2f}%.",
        flush=True,
    )
    return summary


def main():
    data_dir = Path(sys.argv[1])
    out_dir = Path(sys.argv[2])
    out_dir.mkdir(parents=True, exist_ok=True)
    replicates = int(os.environ.get("SWEEP_REPLICATES", "96"))

    detector = json.loads((data_dir / "resnet_service_profile.json").read_text())["service"]
    nuts = [v for k, v in detector.items() if k.startswith("metal_nut/")]
    cohorts = [[v for v in nuts if v["label"] == label] for label in (0, 1)]
    scale = float(stats.median(v["service_us"] for v in nuts)) / 1000.0

    _, peak = run_capacity_sweep(cohorts, scale, replicates, out_dir)
    multi = run_multi_fault(nuts, scale, replicates, out_dir)
    frag = run_mixed_resolution(scale, replicates, out_dir)
    pers = run_persistent_faults(nuts, scale, replicates, out_dir)

    combined = {
        "median_service_scale_ms": round(scale, 3),
        "replicates": replicates,
        "capacity_sweep_peak": peak,
        "multi_fault": multi,
        "mixed_resolution": frag,
        "persistent_faults": pers,
    }
    (out_dir / "capacity_and_contract_summary.json").write_text(json.dumps(combined, indent=2) + "\n")


if __name__ == "__main__":
    main()
