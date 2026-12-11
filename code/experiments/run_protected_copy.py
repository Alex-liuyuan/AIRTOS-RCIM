"""Portable Linux CPU copy isolation microbenchmark under concurrent retired-buffer writes.

Verifies byte-exact SHA-256 payload preservation across 224x224, 1080p, and 4K RGB frames
with 0, 1, and 4 concurrent CPU writer threads targeting disjoint retired allocations.
Uses Python 3 standard library + system libc.memcpy only.
"""
import csv
import ctypes as C
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import threading
import time


def quantile(values, q: float) -> float:
    ordered = sorted(values)
    n = len(ordered)
    pos = (n - 1) * q
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return float(ordered[lo])
    return float(ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo))


def pin_current_thread(cpu_id: int):
    if hasattr(os, "sched_setaffinity"):
        try:
            os.sched_setaffinity(0, {cpu_id})
        except OSError:
            pass


def main():
    out_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("results")
    out_dir.mkdir(parents=True, exist_ok=True)
    replicates = int(os.environ.get("PROTECTED_COPY_REPS", "64"))

    cpus = sorted(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else [0]
    libc = C.CDLL(None)
    memcpy = libc.memcpy
    memcpy.argtypes = [C.c_void_p, C.c_void_p, C.c_size_t]
    memcpy.restype = C.c_void_p

    rows = []
    summary = []
    for width, height in ((224, 224), (1920, 1080), (3840, 2160)):
        size = width * height * 3
        healthy = C.create_string_buffer(bytes([57]) * size, size)
        destination = C.create_string_buffer(size)
        expected = hashlib.sha256(healthy.raw).hexdigest()

        for writers in (0, 1, 4):
            retired = [C.create_string_buffer(size) for _ in range(writers)]
            old = C.create_string_buffer(bytes([229]) * size, size)
            barrier = threading.Barrier(writers + 1)
            stop = threading.Event()
            counts = [0] * writers

            def writer_loop(index: int):
                pin_current_thread(cpus[(index + 1) % len(cpus)])
                barrier.wait()
                while not stop.is_set():
                    memcpy(retired[index], old, size)
                    counts[index] += 1
                    time.sleep(0.0001)

            threads = [threading.Thread(target=writer_loop, args=(i,)) for i in range(writers)]
            for th in threads:
                th.start()

            pin_current_thread(cpus[0])
            barrier.wait()
            # Brief warmup so concurrent writers start actively writing before timed trials.
            if writers:
                time.sleep(0.005)
            start_writes = sum(counts)
            try:
                for rep in range(replicates):
                    t0 = time.perf_counter_ns()
                    memcpy(destination, healthy, size)
                    ns = time.perf_counter_ns() - t0
                    actual = hashlib.sha256(destination.raw).hexdigest()
                    assert actual == expected, f"Payload corruption at {width}x{height} writers={writers}"
                    rows.append({
                        "width": width,
                        "height": height,
                        "bytes": size,
                        "concurrent_retired_writers": writers,
                        "replicate": rep,
                        "copy_ns": ns,
                        "hash_verified": 1,
                        "completed_retired_writes": sum(counts),
                    })
            finally:
                stop.set()
                for th in threads:
                    th.join(timeout=10)
                    assert not th.is_alive()

            if writers:
                assert all(c > 0 for c in counts) and sum(counts) > start_writes

            vals = [r["copy_ns"] for r in rows if r["bytes"] == size and r["concurrent_retired_writers"] == writers]
            summary.append({
                "resolution": f"{width}x{height}",
                "bytes": size,
                "writers": writers,
                "samples": len(vals),
                "verified_hashes": len(vals),
                "p50_us": round(quantile(vals, 0.50) / 1000.0, 2),
                "p95_us": round(quantile(vals, 0.95) / 1000.0, 2),
                "p99_us": round(quantile(vals, 0.99) / 1000.0, 2),
                "retired_write_counts": counts,
            })

    with (out_dir / "protected_copy_trials.csv").open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)

    payload = {
        "scope": "Linux host CPU-to-CPU bounce-copy isolation benchmark under concurrent writes to disjoint retired buffers (not physical DMA or IOMMU)",
        "total_verified_hashes": len(rows),
        "conditions": summary,
    }
    (out_dir / "protected_copy_summary.json").write_text(json.dumps(payload, indent=2) + "\n")
    print(f"[Protected Copy] {len(rows)}/{len(rows)} SHA-256 hashes verified across 224x224, 1080p, 4K.", flush=True)


if __name__ == "__main__":
    main()
