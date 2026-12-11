"""Run C11 runtime E1 late-DMA containment and E2 paired policy replay via libindustrial.so.

Uses deterministic synthetic 224x224x3 RGB frames with calibrated per-image service times
and clean decisions from code/data/{clean_reference.csv,e2_freeze.json} so the artifact runs
completely offline with zero external dataset or third-party Python package dependencies.
"""
import csv
import ctypes as C
import hashlib
import json
import os
from pathlib import Path
from random import Random
import statistics
import sys

FRAME = 224 * 224 * 3
REQUESTS = 120
POLICIES = {"eager": 0, "domain_drain": 1, "lease_hold": 2, "global_pause": 3, "fixed_partition": 4}
CONFIRM = {"clean": 0, "prompt": 1, "staggered_ack": 2, "unconfirmed": 3}

U32 = C.c_uint32
U64 = C.c_uint64

E1_FIELDS = (
    "retired_at", "allocated_at", "staged_at", "write_at", "read_at", "ack_at", "release_at",
    "old_offset", "new_offset", "old_epoch", "old_cookie", "old_generation",
    "new_epoch", "new_cookie", "new_generation", "write_offset", "write_size",
    "hit", "changed", "resident_changed", "stale_rejected", "wrong_ack_rejected", "retained",
    "source_fingerprint", "read_fingerprint", "output_at", "complete",
)
RESP_TIME = ("admit", "dma_start", "read", "finish", "terminal")
RESP_DATA = ("state", "actual_hash", "payload_ok", "retries", "lease_offset", "lease_generation")
TRACK_TIME = ("admit_gate_at", "fault_at", "ack_a", "ack_b", "end", "byte_us", "blocked_before_fault")
TRACK_DATA = (
    "peak_bytes", "stale_events_rejected", "isolation_collisions", "invalid_ack_rejected",
    "residue", "fixed_reserved", "offset_a", "offset_b", "epoch_a", "epoch_b",
    "cookie_a", "cookie_b", "generation_a", "generation_b",
)


class E1Result(C.Structure):
    _fields_ = [(name, U32) for name in E1_FIELDS]


class Request(C.Structure):
    _fields_ = [(k, U64) for k in ("arrival", "deadline")] + [
        (k, U32) for k in ("image", "service", "label", "prediction", "expected_hash")
    ]


class Response(C.Structure):
    _fields_ = [(k, U64) for k in RESP_TIME] + [(k, U32) for k in RESP_DATA]


class Track(C.Structure):
    _fields_ = [(k, U64) for k in TRACK_TIME] + [(k, U32) for k in TRACK_DATA]


def make_synthetic_frame(tag: str) -> bytes:
    """Create a deterministic, distinct 224x224x3 payload without external image assets."""
    digest = hashlib.sha256(tag.encode("utf-8")).digest()
    # Tile 32-byte digest XORed with block index so every 32-byte stripe is distinct.
    blocks = []
    for block_idx in range(FRAME // 32):
        mask = block_idx & 0xFF
        blocks.append(bytes((b ^ mask) for b in digest))
    data = b"".join(blocks)
    assert len(data) == FRAME
    return data


def run_e1_suite(lib, out_dir: Path):
    lib.run_e1.argtypes = [U32] * 7 + [C.c_void_p] * 3 + [C.POINTER(E1Result)]
    lib.run_e1.restype = C.c_int

    old_frame = make_synthetic_frame("retired-dma-frame-A")
    new_frame = make_synthetic_frame("successor-healthy-frame-B")
    assert old_frame != new_frame

    snapshot = C.create_string_buffer(FRAME)
    rows = []
    retires = (("cancel", 0), ("reset", 1))
    windows = (("pre_stage", 1), ("pre_read", 2), ("post_read", 3))
    layouts = (("contiguous", 0), ("disjoint", 1))
    confirms = (("confirmed", 1), ("unconfirmed", 0))
    write_sizes = (4096, FRAME)

    for policy_name in ("eager", "domain_drain", "lease_hold"):
        pid = POLICIES[policy_name]
        for retire_name, retire_id in retires:
            for win_name, win_id in windows:
                for layout_name, gap in layouts:
                    for confirm_name, conf in confirms:
                        for wsize in write_sizes:
                            obs = E1Result()
                            rc = lib.run_e1(
                                pid, retire_id, win_id, gap, wsize, conf, 0,
                                old_frame, new_frame, snapshot, C.byref(obs),
                            )
                            assert rc == 0, f"run_e1 failed rc={rc}"
                            assert obs.complete == 1
                            assert obs.stale_rejected == 1
                            if conf == 1:
                                assert obs.wrong_ack_rejected == 1
                            rows.append({
                                "policy": policy_name,
                                "retire": retire_name,
                                "window": win_name,
                                "layout": layout_name,
                                "confirm": confirm_name,
                                "write_bytes": wsize,
                                "hit": int(obs.hit),
                                "changed": int(obs.changed),
                                "resident_changed": int(obs.resident_changed),
                                "stale_rejected": int(obs.stale_rejected),
                                "wrong_ack_rejected": int(obs.wrong_ack_rejected),
                                "retained_after_run": int(obs.retained),
                                "old_offset": int(obs.old_offset),
                                "new_offset": int(obs.new_offset),
                            })

    with (out_dir / "e1_containment.csv").open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)

    summary = {}
    for policy_name in ("eager", "domain_drain", "lease_hold"):
        subset = [r for r in rows if r["policy"] == policy_name]
        pre_read_contig = [
            r for r in subset if r["window"] == "pre_read" and r["layout"] == "contiguous"
        ]
        summary[policy_name] = {
            "total_runs": len(subset),
            "buffer_hits": sum(r["hit"] for r in subset),
            "read_corruptions": sum(r["changed"] for r in subset),
            "resident_corruptions": sum(r["resident_changed"] for r in subset),
            "pre_read_contiguous_corruptions": sum(r["changed"] for r in pre_read_contig),
            "pre_read_contiguous_total": len(pre_read_contig),
            "stale_isr_rejected_all": all(r["stale_rejected"] == 1 for r in subset),
            "wrong_ack_rejected_all_confirmed": all(
                r["wrong_ack_rejected"] == 1 for r in subset if r["confirm"] == "confirmed"
            ),
            "unconfirmed_still_retained": sum(
                r["retained_after_run"] for r in subset if r["confirm"] == "unconfirmed"
            ),
        }

    # Core E1 invariant assertions matching Section V-A:
    # Eager corrupts every pre_read contiguous trial; Domain-drain and Per-lease have 0 corruptions.
    assert summary["eager"]["pre_read_contiguous_corruptions"] == summary["eager"]["pre_read_contiguous_total"]
    assert summary["domain_drain"]["read_corruptions"] == 0
    assert summary["domain_drain"]["resident_corruptions"] == 0
    assert summary["lease_hold"]["read_corruptions"] == 0
    assert summary["lease_hold"]["resident_corruptions"] == 0

    (out_dir / "e1_summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(
        f"[E1] {len(rows)} trials passed: eager corrupts "
        f"{summary['eager']['pre_read_contiguous_corruptions']}/{summary['eager']['pre_read_contiguous_total']} "
        f"pre_read contiguous; domain_drain=0, lease_hold=0.",
        flush=True,
    )
    return summary


def build_trajectory(seed: int, pattern: str, interval: int, images, hashes):
    rng = Random(seed)
    by_label = [[i for i, x in enumerate(images) if x["defect"] == label] for label in (0, 1)]
    items = []
    for i in range(REQUESTS):
        group, rank = divmod(i, 4)
        arrival = (
            4 * group * interval
            + (rank * interval if pattern == "staggered" else rank * max(1, interval // 16))
            + 1000
        )
        station = i % 2
        image_idx = rng.choice(by_label[int(rng.random() < 0.20)])
        ref = images[image_idx]
        items.append(
            Request(
                arrival,
                arrival + (160_000, 360_000)[station],
                image_idx,
                ref["service_us"],
                ref["defect"],
                ref["decision"],
                hashes[image_idx],
            )
        )
    return (Request * REQUESTS)(*items)


def run_e2_suite(lib, data_dir: Path, out_dir: Path, replicates: int):
    lib.run_e2.argtypes = [U32] * 6 + [C.c_void_p, C.POINTER(Request), C.POINTER(Response), C.POINTER(Track)]
    lib.run_e2.restype = C.c_int
    lib.fingerprint.argtypes = [C.c_void_p, C.c_size_t]
    lib.fingerprint.restype = U32

    cfg = json.loads((data_dir / "e2_freeze.json").read_text())
    cpu = int(cfg["cpu_budget_us"])
    dma = int(cfg["dma_us"])
    s_us = int(cfg["S_us"])
    nominal = float(cfg["clean_saturated_interval_us"])

    with (data_dir / "clean_reference.csv").open(newline="") as handle:
        all_rows = list(csv.DictReader(handle))
    images = [
        {
            "image": row["image"],
            "defect": int(row["defect"]),
            "decision": int(row["decision"]),
            "service_us": int(row["service_us"]),
        }
        for row in all_rows
        if row["image"].startswith("metal_nut/")
    ]
    assert len(images) == 115

    frames = [make_synthetic_frame(row["image"]) for row in images]
    bank = b"".join(frames)
    hashes = [int(lib.fingerprint(frame_bytes, FRAME)) for frame_bytes in frames]

    policies = ("global_pause", "fixed_partition", "domain_drain", "lease_hold")
    pools = (2, 4, 8)
    loads = (55, 85)
    patterns = ("staggered", "burst")
    confirms = ("clean", "prompt", "staggered_ack", "unconfirmed")

    track_rows = []
    cell_summary = []

    for pool in pools:
        for load_pct in loads:
            interval = max(1, round(nominal * 100 / load_pct))
            for pattern in patterns:
                for confirm_name in confirms:
                    per_policy_rates = {p: [] for p in policies}
                    for rep in range(replicates):
                        seed = 20261127 + pool * 10000 + load_pct * 100 + rep * 17 + (0 if pattern == "staggered" else 1)
                        reqs = build_trajectory(seed, pattern, interval, images, hashes)
                        for policy_name in policies:
                            if policy_name == "fixed_partition" and pool == 2:
                                # Fixed partition reserves 2 slots permanently; pool=2 leaves 0 healthy slots.
                                pass
                            obs = (Response * REQUESTS)()
                            track = Track()
                            rc = lib.run_e2(
                                POLICIES[policy_name],
                                pool,
                                cpu,
                                dma,
                                s_us,
                                CONFIRM[confirm_name],
                                bank,
                                reqs,
                                obs,
                                C.byref(track),
                            )
                            assert rc == 0, f"run_e2 failed rc={rc}"
                            assert track.isolation_collisions == 0
                            correct_on_time = 0
                            corrupt = 0
                            for r, o in zip(reqs, obs):
                                assert o.state in (2, 3, 4, 5)
                                if o.state == 2:
                                    if o.payload_ok == 0:
                                        corrupt += 1
                                    elif o.finish <= r.deadline and r.label == r.prediction:
                                        correct_on_time += 1
                            assert corrupt == 0
                            rate = 100.0 * correct_on_time / REQUESTS
                            per_policy_rates[policy_name].append(rate)
                            track_rows.append({
                                "pool": pool,
                                "load_pct": load_pct,
                                "pattern": pattern,
                                "confirm": confirm_name,
                                "replicate": rep,
                                "policy": policy_name,
                                "correct_on_time": correct_on_time,
                                "delivered_pct": round(rate, 4),
                                "isolation_collisions": int(track.isolation_collisions),
                                "stale_events_rejected": int(track.stale_events_rejected),
                                "invalid_ack_rejected": int(track.invalid_ack_rejected),
                                "peak_held_bytes": int(track.peak_bytes),
                                "residue_bytes": int(track.residue),
                            })

                    diffs = [
                        a - b
                        for a, b in zip(per_policy_rates["lease_hold"], per_policy_rates["domain_drain"])
                    ]
                    cell_summary.append({
                        "pool": pool,
                        "load_pct": load_pct,
                        "pattern": pattern,
                        "confirm": confirm_name,
                        "replicates": replicates,
                        "lease_hold_mean_pct": round(statistics.mean(per_policy_rates["lease_hold"]), 4),
                        "domain_drain_mean_pct": round(statistics.mean(per_policy_rates["domain_drain"]), 4),
                        "global_pause_mean_pct": round(statistics.mean(per_policy_rates["global_pause"]), 4),
                        "fixed_partition_mean_pct": round(statistics.mean(per_policy_rates["fixed_partition"]), 4),
                        "delta_lease_minus_domain_pp": round(statistics.mean(diffs), 4),
                    })

    # Verify Proposition 1 qualitative boundary directly on C runtime outputs:
    # 1. At pool=2 under staggered_ack, per-lease strictly outperforms domain-drain.
    # 2. At pool=8 (N_free >= 2), per-lease minus domain-drain is exactly 0.00 pp.
    # 3. Under unconfirmed (permanent ACK loss), per-lease equals domain-drain (fail-closed).
    staggered_pool2 = [
        c for c in cell_summary if c["pool"] == 2 and c["confirm"] == "staggered_ack"
    ]
    assert all(c["delta_lease_minus_domain_pp"] > 0.0 for c in staggered_pool2)
    pool8_cells = [c for c in cell_summary if c["pool"] == 8]
    assert all(abs(c["delta_lease_minus_domain_pp"]) < 1e-9 for c in pool8_cells)
    unconfirmed_cells = [c for c in cell_summary if c["confirm"] == "unconfirmed"]
    assert all(abs(c["delta_lease_minus_domain_pp"]) < 1e-9 for c in unconfirmed_cells)

    with (out_dir / "e2_tracks.csv").open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(track_rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(track_rows)

    with (out_dir / "e2_cell_summary.csv").open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(cell_summary[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(cell_summary)

    e2_summary = {
        "total_runs": len(track_rows),
        "total_requests": len(track_rows) * REQUESTS,
        "isolation_collisions": 0,
        "pool2_staggered_ack_cells": staggered_pool2,
        "pool8_max_abs_delta_pp": max(abs(c["delta_lease_minus_domain_pp"]) for c in pool8_cells),
        "unconfirmed_max_abs_delta_pp": max(abs(c["delta_lease_minus_domain_pp"]) for c in unconfirmed_cells),
    }
    (out_dir / "e2_summary.json").write_text(json.dumps(e2_summary, indent=2) + "\n")
    best_p2 = max(staggered_pool2, key=lambda c: c["delta_lease_minus_domain_pp"])
    print(
        f"[E2] {len(track_rows)} C-runtime runs ({len(track_rows) * REQUESTS} requests), "
        f"0 collisions; peak pool=2 staggered_ack gain=+{best_p2['delta_lease_minus_domain_pp']:.2f} pp; "
        f"pool=8 delta=0.00 pp; unconfirmed delta=0.00 pp.",
        flush=True,
    )
    return e2_summary


def main():
    lib_path = Path(sys.argv[1])
    data_dir = Path(sys.argv[2])
    out_dir = Path(sys.argv[3])
    replicates = int(os.environ.get("E2_REPLICATES", "16"))
    out_dir.mkdir(parents=True, exist_ok=True)
    lib = C.CDLL(str(lib_path))
    run_e1_suite(lib, out_dir)
    run_e2_suite(lib, data_dir, out_dir, replicates)


if __name__ == "__main__":
    main()
