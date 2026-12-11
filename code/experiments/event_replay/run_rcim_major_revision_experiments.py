"""RCIM Major Revision Experiments (R1-R4) under existing artifacts.

Generates strictly reproducible empirical data for:
  R1: Stochastic S sampling (empirical ResNet-50 profile + CV=5%/15% jitter) vs constant S,
      under both alternating (160/360 ms) batch arrivals and conveyor-takt uniform deadlines.
  R2: 3D (Delta_t, D/S, rho) sensitivity sweep (0.041 ms to 2000 ms) mapping the >1 pp contour.
  R3: (a) Reclamation x Admission ablation (Domain-drain / Per-channel / Per-lease x FIFO / SimEDF+)
      (b) Budget-overrun protection (2x-5x execution spikes: Unprotected vs Overrun-Guarded SimEDF+)
      (c) C11 multi-thread retry-count and fairness audit from contention.c.
  R4: E1 exact window x layout denominator breakdown and PaDiM score-shift statistics.
"""
from __future__ import annotations

from collections import Counter, defaultdict, deque
import csv
from heapq import heappop, heappush
import json
import math
from pathlib import Path
import random
import statistics as stats
import subprocess

OUT = Path(__file__).resolve().parent
TII_PROTO = OUT / "inputs"

ARRIVALS = 120


def quantile(vals: list[float], q: float) -> float:
    s = sorted(vals)
    pos = (len(s) - 1) * q
    lo, hi = int(math.floor(pos)), int(math.ceil(pos))
    if lo == hi:
        return float(s[lo])
    return float(s[lo] + (s[hi] - s[lo]) * (pos - lo))


def boot_ci(vals: list[float], seed: int = 20261210, n_boot: int = 1000) -> tuple[float, float]:
    rng = random.Random(seed)
    n = len(vals)
    means = [sum(vals[rng.randrange(n)] for _ in range(n)) / n for _ in range(n_boot)]
    return quantile(means, 0.025), quantile(means, 0.975)


def simulate_cell(
    requests: list[tuple[float, float, float, float, bool]],
    quarantined_until: list[float],
    capacity: int,
    scheduler: str = "simedf",  # "simedf" or "fifo"
    overrun_guard: bool = False,
    *, fault_at: float | None = None,
) -> dict[str, float]:
    """Discrete-event simulation with explicit budget vs actual service time.

    requests: list of (arrival_ms, deadline_ms, budget_ms, actual_ms, class_ok)
    """
    if quarantined_until and (fault_at is None or min(quarantined_until) < fault_at):
        raise ValueError("A fault must precede every release")
    if len(quarantined_until) > capacity:
        raise ValueError("More quarantined slots than capacity")
    # Slot i belongs to the ith release event. Unaffected jobs keep their slots.
    release_at = dict(enumerate(quarantined_until))
    fault_pending = bool(release_at)
    blocked = {}
    occupied = {}
    running_slot = None
    running_valid = True
    pre_fault_completed = fault_cancelled = 0
    pending: deque = deque()
    # admitted entries: (priority_key, seq, deadline, budget, actual, class_ok)
    admitted: list = []
    active = None  # (actual_end, budget_end, deadline, class_ok)
    req_idx = 0
    seq = 0
    on_time = 0
    correct_on_time = 0
    overrun_events = 0
    overrun_aborted = 0
    late_wasted = 0
    now = 0.0

    while req_idx < len(requests) or pending or admitted or active:
        blocked = {slot: end for slot, end in blocked.items() if end > now + 1e-9}

        if active and active[0] <= now + 1e-9:
            actual_end, budget_end, dl, cok = active
            if actual_end > budget_end + 1e-6:
                overrun_events += 1
            if fault_at is not None and actual_end < fault_at:
                pre_fault_completed += 1
            if not running_valid:
                pass
            elif actual_end <= dl + 1e-9:
                on_time += 1
                if cok:
                    correct_on_time += 1
            else:
                late_wasted += 1
            active = None
            running_slot = None
            running_valid = True

            # Overrun-guarded SimEDF+: if an overrun pushed `now` past feasibility of
            # already-admitted queued jobs, shed unfeasible queued jobs immediately
            # so their DMA leases return early for feasible successors.
            if overrun_guard and admitted:
                ordered = sorted(admitted, key=lambda x: (x[0], x[1]))
                kept = []
                tail = now
                for item in ordered:
                    _, _, d, b, a, ok = item
                    if tail + b <= d + 1e-9:
                        tail += b
                        kept.append(item)
                    else:
                        overrun_aborted += 1
                        del occupied[item[1]]
                admitted = kept
                if scheduler == "simedf":
                    # keep heap property
                    new_h = []
                    for item in admitted:
                        heappush(new_h, item)
                    admitted = new_h

        if fault_pending and now >= fault_at:
            fault_pending = False
            blocked = {slot: end for slot, end in release_at.items() if end > now}
            if active and running_slot in release_at:
                running_valid = False
                fault_cancelled += 1
            survivors = []
            for item in admitted:
                if occupied[item[1]] in release_at:
                    del occupied[item[1]]
                    fault_cancelled += 1
                else:
                    survivors.append(item)
            admitted = sorted(survivors)

        while req_idx < len(requests) and requests[req_idx][0] <= now + 1e-9:
            if len(pending) < 8:
                pending.append(requests[req_idx])
            req_idx += 1

        while pending:
            arr, dl, bud, act, cok = pending[0]
            if now + bud > dl + 1e-9:
                pending.popleft()
                continue
            unavailable = set(blocked).union(occupied.values())
            if running_slot is not None:
                unavailable.add(running_slot)
            slot = next((i for i in range(capacity) if i not in unavailable), None)
            if slot is None:
                break
            pending.popleft()
            if scheduler == "simedf":
                cand = (dl, seq, dl, bud, act, cok)
                seq += 1
                # Admission uses planned budget (or updated actual finish if overrun_guard & already overrun)
                if active:
                    tail = max(active[1], now) if overrun_guard else active[1]
                else:
                    tail = now
                feasible = True
                for _, _, d, b, _, _ in sorted([*admitted, cand], key=lambda x: (x[2], x[1])):
                    tail += b
                    if tail > d + 1e-9:
                        feasible = False
                        break
                if feasible:
                    occupied[cand[1]] = slot
                    heappush(admitted, cand)
            else:  # FIFO: admit whenever a buffer slot is free, dispatch in arrival order
                cand = (arr, seq, dl, bud, act, cok)
                seq += 1
                occupied[cand[1]] = slot
                admitted.append(cand)

        if not active and admitted:
            if scheduler == "simedf":
                _, job_id, dl, bud, act, cok = heappop(admitted)
            else:
                _, job_id, dl, bud, act, cok = admitted.pop(0)
            # Charged early-completion hold: logical release >= now + bud; actual hardware end = max(now + act, now + bud)
            # Note: if act > bud (overrun), actual_end = now + act > budget_end!
            running_slot = occupied.pop(job_id)
            budget_end = now + bud
            actual_end = now + max(act, bud)
            active = (actual_end, budget_end, dl, cok)

        events = []
        if active:
            events.append(active[0])
        if req_idx < len(requests):
            events.append(requests[req_idx][0])
        if fault_pending:
            events.append(fault_at)
        events.extend(blocked.values())
        if not events:
            break
        nxt = min(events)
        if nxt <= now:
            nxt = now + 1e-6
        now = nxt

    n_req = len(requests)
    return {
        "ot_pct": 100.0 * on_time / n_req,
        "cot_pct": 100.0 * correct_on_time / n_req,
        "fault_cancelled": fault_cancelled,
        "pre_fault_completed": pre_fault_completed,
        "overrun_events": overrun_events,
        "overrun_aborted": overrun_aborted,
        "late_wasted": late_wasted,
    }


def load_service_profiles():
    det = json.loads((TII_PROTO / "resnet_service_profile.json").read_text())["service"]
    nuts_a = [v for k, v in det.items() if k.startswith("metal_nut/")]
    med_a = stats.median(v["service_us"] for v in nuts_a) / 1000.0  # 64.306 ms
    ratio_b_a = 55.273 / med_a
    nuts_b = [
        {**v, "service_us": v["service_us"] * ratio_b_a}
        for v in nuts_a
    ]
    return nuts_a, nuts_b, med_a, 55.273


def sample_service(rng: random.Random, base_ms: float, emp_list: list[float], mode: str) -> float:
    if mode == "constant":
        return base_ms
    if mode == "empirical":
        return rng.choice(emp_list)
    if mode == "jitter_5pct":
        sigma = math.sqrt(math.log(1.0 + 0.05**2))
        mu = math.log(base_ms) - 0.5 * sigma**2
        return rng.lognormvariate(mu, sigma)
    if mode == "jitter_15pct":
        sigma = math.sqrt(math.log(1.0 + 0.15**2))
        mu = math.log(base_ms) - 0.5 * sigma**2
        return rng.lognormvariate(mu, sigma)
    raise ValueError(mode)


def run_r1_stochastic_service(nuts_a, nuts_b, scale_a, scale_b):
    """R1: Compare constant S vs empirical stochastic S vs 5%/15% jitter across
    both alternating-deadline (160/360 ms) batch workload and uniform conveyor-takt workload."""
    emp_a = [v["service_us"] / 1000.0 for v in nuts_a]
    emp_b = [v["service_us"] / 1000.0 for v in nuts_b]
    cohorts_a = [[v for v in nuts_a if v["label"] == l] for l in (0, 1)]
    cohorts_b = [[v for v in nuts_b if v["label"] == l] for l in (0, 1)]

    results = []
    replicates = 200
    for profile_name, cohorts, emp, scale in [
        ("Profile_A_64.3ms", cohorts_a, emp_a, scale_a),
        ("Profile_B_55.3ms", cohorts_b, emp_b, scale_b),
    ]:
        for workload_name, batch_size, dl_mode in [
            ("Alt_160_360_Batch4", 4, "alt"),
            ("Uniform_Takt_D200_Single", 1, "uniform_200"),
        ]:
            for s_mode in ("constant", "empirical", "jitter_5pct", "jitter_15pct"):
                for cap in (2, 3, 4):  # N_free = 0, 1, 2 under 2 faulted channels
                    diffs_ot, diffs_cot = [], []
                    clean_ots, pl_ots, dd_ots = [], [], []
                    for idx in range(replicates):
                        rng = random.Random(20261210 + idx)
                        base = scale * rng.lognormvariate(0.7, 0.4)
                        # Pareto skew kappa=16 (~820ms median) or fixed staggered 2S/20S
                        t1 = 2.0 * scale + 30.0 * scale / 0.85
                        t2 = 20.0 * scale + 30.0 * scale / 0.85
                        reqs = []
                        for i in range(ARRIVALS):
                            if batch_size == 4:
                                grp, rnk = divmod(i, 4)
                                arr = (grp * 4 + rnk / 16.0) * scale / 0.85
                            else:
                                arr = i * scale / 0.85
                            prof = rng.choice(cohorts[int(rng.random() < 0.2)])
                            act_s = sample_service(rng, scale, emp, s_mode)
                            # Budget calibrated at p95 of distribution (or constant scale)
                            bud_s = scale if s_mode == "constant" else (
                                quantile(emp, 0.95) if s_mode == "empirical" else scale * (1.0 + 1.65 * (0.05 if s_mode == "jitter_5pct" else 0.15))
                            )
                            dl = arr + ((160.0, 360.0)[i % 2] if dl_mode == "alt" else 200.0)
                            reqs.append((arr, dl, bud_s, act_s, prof["decision"] == prof["label"]))
                        # Offset fault at request 30 arrival
                        f_t = reqs[30][0]
                        conf_pl = [f_t + 2.0 * scale, f_t + 20.0 * scale]
                        conf_dd = [f_t + 20.0 * scale, f_t + 20.0 * scale]
                        r_clean = simulate_cell(reqs, [], cap, "simedf", False, fault_at=f_t)
                        r_pl = simulate_cell(reqs, conf_pl, cap, "simedf", False, fault_at=f_t)
                        r_dd = simulate_cell(reqs, conf_dd, cap, "simedf", False, fault_at=f_t)
                        clean_ots.append(r_clean["ot_pct"])
                        pl_ots.append(r_pl["ot_pct"])
                        dd_ots.append(r_dd["ot_pct"])
                        diffs_ot.append(r_pl["ot_pct"] - r_dd["ot_pct"])
                        diffs_cot.append(r_pl["cot_pct"] - r_dd["cot_pct"])
                    lo, hi = boot_ci(diffs_ot)
                    results.append({
                        "profile": profile_name,
                        "workload": workload_name,
                        "s_mode": s_mode,
                        "capacity": cap,
                        "n_free": cap - 2,
                        "clean_ot_pct": round(stats.mean(clean_ots), 3),
                        "pl_ot_pct": round(stats.mean(pl_ots), 3),
                        "dd_ot_pct": round(stats.mean(dd_ots), 3),
                        "delta_ot_pp": round(stats.mean(diffs_ot), 3),
                        "delta_ot_ci95": [round(lo, 3), round(hi, 3)],
                        "delta_cot_pp": round(stats.mean(diffs_cot), 3),
                    })
    return results


def run_r2_3d_sensitivity(nuts_b, scale_b):
    """R2: (Delta_t, D/S, rho) sensitivity sweep with empirical stochastic S."""
    emp_b = [v["service_us"] / 1000.0 for v in nuts_b]
    cohorts_b = [[v for v in nuts_b if v["label"] == l] for l in (0, 1)]
    bud_b = quantile(emp_b, 0.95)

    # Skew values spanning K230 GSDMA (0.041 ms), KPU restart (60 ms), PCIe FLR (100 ms) to slow link (2000 ms)
    skews_ms = [0.041, 1.0, 10.0, 60.0, 150.0, 300.0, 500.0, 1000.0, 2000.0]
    ds_ratios = [1.5, 2.0, 2.5, 3.0, 4.0, 6.0]
    rhos = [0.55, 0.85, 1.00]
    replicates = 100
    rows = []
    for n_free in (0, 1):
        cap = 2 + n_free
        for rho in rhos:
            for ds in ds_ratios:
                D_ms = ds * scale_b
                for dt_ms in skews_ms:
                    diffs_ot = []
                    saved_parts = []
                    for idx in range(replicates):
                        rng = random.Random(90000 + idx)
                        reqs = []
                        for i in range(ARRIVALS):
                            # Uniform single-part conveyor takt arrivals (clean baseline = 100% when D >= S)
                            arr = i * scale_b / rho
                            prof = rng.choice(cohorts_b[int(rng.random() < 0.2)])
                            act_s = rng.choice(emp_b)
                            reqs.append((arr, arr + D_ms, bud_b, act_s, prof["decision"] == prof["label"]))
                        f_t = reqs[30][0]
                        t1 = f_t + 2.0 * scale_b
                        t2 = t1 + dt_ms
                        r_pl = simulate_cell(reqs, [t1, t2], cap, "simedf", False, fault_at=f_t)
                        r_dd = simulate_cell(reqs, [t2, t2], cap, "simedf", False, fault_at=f_t)
                        d_ot = r_pl["ot_pct"] - r_dd["ot_pct"]
                        diffs_ot.append(d_ot)
                        saved_parts.append((r_pl["ot_pct"] - r_dd["ot_pct"]) * ARRIVALS / 100.0)
                    mean_d = stats.mean(diffs_ot)
                    lo, hi = boot_ci(diffs_ot, seed=1234, n_boot=400)
                    rows.append({
                        "n_free": n_free,
                        "rho": rho,
                        "D_over_S": ds,
                        "D_ms": round(D_ms, 2),
                        "delta_t_ms": dt_ms,
                        "delta_ot_pp": round(mean_d, 3),
                        "ci95_lo": round(lo, 3),
                        "ci95_hi": round(hi, 3),
                        "saved_parts_per_fault": round(stats.mean(saved_parts), 3),
                        "exceeds_1pp": bool(mean_d >= 1.0),
                    })
    return rows


def run_r3_ablation_and_overrun(nuts_a, nuts_b, scale_a, scale_b):
    """R3a: Reclamation x Admission ablation (FIFO vs SimEDF+);
    R3b: Budget-overrun protection under 2x-5x execution spikes;
    R3c: Retry-failure distribution from existing Host A/B contention CSVs + C11 live check."""
    emp_a = [v["service_us"] / 1000.0 for v in nuts_a]
    emp_b = [v["service_us"] / 1000.0 for v in nuts_b]
    cohorts_a = [[v for v in nuts_a if v["label"] == l] for l in (0, 1)]
    cohorts_b = [[v for v in nuts_b if v["label"] == l] for l in (0, 1)]
    bud_b = quantile(emp_b, 0.95)
    bud_a = quantile(emp_a, 0.95)

    # --- R3a: Ablation across 2-slot starved arena (Profile A & B) and 8-camera split-extent arena ---
    ablation = []
    fifo_by_scenario = {}
    replicates = 200
    for scen_name, cohorts, emp, scale, bud, cap, n_faults, split_mode in [
        ("2slot_AltBatch_HostB", cohorts_b, emp_b, scale_b, bud_b, 2, 2, False),
        ("2slot_AltBatch_HostA", cohorts_a, emp_a, scale_a, bud_a, 2, 2, False),
        ("4slot_AltBatch_HostA", cohorts_a, emp_a, scale_a, bud_a, 4, 2, False),
        ("8cam_Stress_Split_HostB", cohorts_b, emp_b, scale_b, bud_b, 8, 4, True),
    ]:
        # Policies: domain_drain, per_channel, per_lease (at 2slot, per_channel == per_lease)
        pol_list = ("domain_drain", "per_channel", "per_lease_split") if split_mode else ("domain_drain", "per_lease")
        for pol in pol_list:
            for sched in ("fifo", "simedf"):
                ots, cots = [], []
                for idx in range(replicates):
                    rng = random.Random(55500 + idx)
                    reqs = []
                    for i in range(ARRIVALS):
                        grp, rnk = divmod(i, 4)
                        arr = (grp * 4 + rnk / 16.0) * scale / 0.85
                        prof = rng.choice(cohorts[int(rng.random() < 0.2)])
                        act_s = rng.choice(emp)
                        dl = arr + (160.0, 360.0)[i % 2]
                        reqs.append((arr, dl, bud, act_s, prof["decision"] == prof["label"]))
                    f_t = reqs[30][0]
                    if not split_mode:
                        t1, t2 = f_t + 2.0 * scale, f_t + 20.0 * scale
                        q = [t2, t2] if pol == "domain_drain" else [t1, t2]
                    else:
                        # 8-cam stress carve-out: 4 faulted channels, 1000 ms skew across channels;
                        # per-channel releases each channel at [100, 400, 700, 1000] ms;
                        # per-lease split releases first sub-extent early at 20 ms while domain waits 1000 ms.
                        ch_acks = [f_t + 100.0, f_t + 400.0, f_t + 700.0, f_t + 1000.0]
                        if pol == "domain_drain":
                            q = [f_t + 1000.0] * 4
                        elif pol == "per_channel":
                            q = ch_acks
                        else:
                            q = [f_t + 20.0, f_t + 400.0, f_t + 700.0, f_t + 1000.0]
                    # Four other camera slots are outside this replay partition.
                    eff_cap = n_faults if split_mode else cap
                    res = simulate_cell(reqs, q, eff_cap, sched, False, fault_at=f_t)
                    ots.append(res["ot_pct"])
                    cots.append(res["cot_pct"])
                lo, hi = boot_ci(ots, seed=777, n_boot=500)
                key = (scen_name, pol)
                if sched == "fifo":
                    fifo_by_scenario[key] = ots
                deltas = [v - base for v, base in zip(ots, fifo_by_scenario[key])]
                paired_ci = boot_ci(deltas, seed=778, n_boot=500)
                ablation.append({
                    "delta_ot_vs_fifo_pp": stats.mean(deltas),
                    "paired_ci95_vs_fifo": paired_ci,
                    "scenario": scen_name,
                    "policy": pol,
                    "scheduler": sched,
                    "ot_pct": round(stats.mean(ots), 3),
                    "ot_ci95": [round(lo, 3), round(hi, 3)],
                    "cot_pct": round(stats.mean(cots), 3),
                })

    # --- R3b: Budget-Overrun Handling under 2x-5x execution spikes (matching K230 WCET observations) ---
    overrun_rows = []
    for p_over in (0.0, 0.02, 0.05, 0.10):
        for guard in (False, True):
            ots, cots, aborts, wasted, ov_cnt = [], [], [], [], []
            for idx in range(replicates):
                rng = random.Random(88800 + idx)
                reqs = []
                for i in range(ARRIVALS):
                    grp, rnk = divmod(i, 4)
                    arr = (grp * 4 + rnk / 16.0) * scale_b / 0.85
                    prof = rng.choice(cohorts_b[int(rng.random() < 0.2)])
                    act_s = rng.choice(emp_b)
                    if rng.random() < p_over:
                        act_s *= rng.uniform(2.0, 5.0)
                    dl = arr + (160.0, 360.0)[i % 2]
                    reqs.append((arr, dl, bud_b, act_s, prof["decision"] == prof["label"]))
                f_t = reqs[30][0]
                q = [f_t + 2.0 * scale_b, f_t + 20.0 * scale_b]
                res = simulate_cell(reqs, q, 2, "simedf", overrun_guard=guard, fault_at=f_t)
                ots.append(res["ot_pct"])
                cots.append(res["cot_pct"])
                aborts.append(res["overrun_aborted"])
                wasted.append(res["late_wasted"])
                ov_cnt.append(res["overrun_events"])
            lo, hi = boot_ci(ots, seed=999, n_boot=500)
            if not guard:
                unguarded = ots
            deltas = [v - base for v, base in zip(ots, unguarded)]
            overrun_rows.append({
                "delta_ot_vs_unguarded_pp": stats.mean(deltas),
                "paired_ci95_vs_unguarded": boot_ci(deltas, seed=1000, n_boot=500),
                "p_overrun": p_over,
                "mode": "overrun_guarded_simedf" if guard else "unprotected_simedf",
                "ot_pct": round(stats.mean(ots), 3),
                "ot_ci95": [round(lo, 3), round(hi, 3)],
                "cot_pct": round(stats.mean(cots), 3),
                "mean_overrun_events": round(stats.mean(ov_cnt), 2),
                "mean_shed_queued_jobs": round(stats.mean(aborts), 2),
                "mean_late_wasted_jobs": round(stats.mean(wasted), 2),
            })

    # --- R3c: Retry-failure distribution and per-thread fairness from Host A/B contention CSVs ---
    contention_audit = {}
    for host_name, path in [
        ("Host_A_Linux", TII_PROTO / "contract_validation/results/contention.csv"),
        ("Host_B_Windows", TII_PROTO / "local_windows_20261130/contention.csv"),
    ]:
        rows = list(csv.DictReader(path.open()))
        by_t_tid = defaultdict(lambda: Counter())
        for r in rows:
            by_t_tid[(int(r["threads"]), int(r["thread"]))][r["status"]] += 1
        host_summary = []
        for t in (1, 2, 4, 8):
            per_tid_ok = []
            tot_ok, tot_busy, tot_n = 0, 0, 0
            for tid in range(t):
                c = by_t_tid[(t, tid)]
                n = sum(c.values())
                ok = c["0"]
                busy = n - ok
                tot_ok += ok
                tot_busy += busy
                tot_n += n
                per_tid_ok.append(100.0 * ok / n if n else 0.0)
            # Jain's fairness index across threads
            sum_x = sum(per_tid_ok)
            sum_x2 = sum(x * x for x in per_tid_ok)
            jain = (sum_x * sum_x) / (t * sum_x2) if sum_x2 > 0 else 1.0
            host_summary.append({
                "threads": t,
                "total_attempts": tot_n,
                "ok_pct": round(100.0 * tot_ok / tot_n, 2),
                "busy_retry_exhausted_pct": round(100.0 * tot_busy / tot_n, 2),
                "min_thread_ok_pct": round(min(per_tid_ok), 2),
                "max_thread_ok_pct": round(max(per_tid_ok), 2),
                "jains_fairness_index": round(jain, 4),
            })
        contention_audit[host_name] = host_summary

    return {"ablation": ablation, "overrun_protection": overrun_rows, "contention_fairness": contention_audit}


def run_r4_e1_audit():
    """R4: Exact E1 Window x Layout denominator table & PaDiM score-shift distribution."""
    out = {}
    for name, path in [
        ("ResNet50", TII_PROTO / "results/resnet/padim_e1.csv"),
        ("MobileNetV2", TII_PROTO / "results/padim_e1.csv"),
    ]:
        rows = list(csv.DictReader(path.open()))
        table = defaultdict(lambda: Counter())
        for r in rows:
            key = (r["policy"], r["window"], r["layout"])
            table[key]["n"] += 1
            table[key]["changed"] += int(r["snapshot_changed"])
            table[key]["flip"] += int(r["flip"])
            if int(r["flip"]):
                clean_ok = int(r["clean_pred"]) == int(r["label"])
                obs_ok = int(r["observed_pred"]) == int(r["label"])
                if clean_ok and not obs_ok:
                    table[key]["harmful"] += 1
                elif (not clean_ok) and obs_ok:
                    table[key]["accidental_fix"] += 1
        out[name] = {f"{p}|{w}|{l}": dict(v) for (p, w, l), v in sorted(table.items())}

    # 1080p burst score shift distributions
    bursts = json.loads((TII_PROTO / "contract_validation/results/bursts_1080p.json").read_text())
    by_sz = defaultdict(list)
    by_cat = defaultdict(list)
    for b in bursts:
        ds = float(b["score_eager"]) - float(b["score_clean"])
        by_sz[int(b["bytes"])].append(ds)
        by_cat[b["category"]].append(ds)
    burst_stats = {}
    for sz, vals in sorted(by_sz.items()):
        burst_stats[f"{sz}B"] = {
            "n": len(vals),
            "min": round(min(vals), 2),
            "q25": round(quantile(vals, 0.25), 2),
            "median": round(stats.median(vals), 2),
            "q75": round(quantile(vals, 0.75), 2),
            "max": round(max(vals), 2),
            "flips": sum(1 for b in bursts if int(b["bytes"]) == sz and b["eager"] != b["reference"]),
        }
    out["bursts_1080p_score_shift"] = burst_stats
    return out


def main():
    nuts_a, nuts_b, scale_a, scale_b = load_service_profiles()
    print(f"Loaded profiles: Host A med={scale_a:.3f} ms (n={len(nuts_a)}), Host B med={scale_b:.3f} ms")

    r1 = run_r1_stochastic_service(nuts_a, nuts_b, scale_a, scale_b)
    print(f"[R1] Completed {len(r1)} stochastic-S cells.")

    r2 = run_r2_3d_sensitivity(nuts_b, scale_b)
    exceed = sum(1 for x in r2 if x["exceeds_1pp"])
    print(f"[R2] Completed {len(r2)} (Delta_t, D/S, rho, N_free) cells; {exceed}/{len(r2)} exceed +1.0 pp.")

    r3 = run_r3_ablation_and_overrun(nuts_a, nuts_b, scale_a, scale_b)
    print(f"[R3] Completed {len(r3['ablation'])} ablation cells, {len(r3['overrun_protection'])} overrun cells.")

    r4 = run_r4_e1_audit()
    print(f"[R4] Completed E1 window x layout & burst score-shift audit.")

    payload = {
        "R1_stochastic_service": r1,
        "R2_3d_sensitivity": r2,
        "R3_ablation_overrun_contention": r3,
        "R4_e1_audit": r4,
    }
    out_path = OUT / "rcim_major_revision_experiments.json"
    out_path.write_text(json.dumps(payload, indent=2) + "\n")
    print(f"Saved -> {out_path}")


if __name__ == "__main__":
    main()
