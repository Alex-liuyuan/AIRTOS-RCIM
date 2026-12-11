"""Redraw Figure 5 from the records distributed in the supplementary artifact."""
import argparse
import csv
import json
import re
from collections import defaultdict
from pathlib import Path
from statistics import median, quantiles

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.patches import Patch

NAVY, PALE_NAVY = "#182072", "#babdd5"
TEAL, PALE_TEAL = "#007b91", "#b3e0e9"
ORANGE, GRAY, INK = "#c44d00", "#636360", "#222222"
THREADS = (1, 2, 4, 8)
HOSTS = (
    ("Linux Xeon", "contract_validation/results/contention.csv", NAVY, "o"),
    ("Windows i5", "local_windows_20261130/contention.csv", TEAL, "s"),
)
TARGETS = ("virt64", "lm3s6965evb", "mps2-an385", "mps2-an386", "mps2-an500")


def read_hosts(input_dir):
    hosts = {}
    for name, filename, _, _ in HOSTS:
        grouped = defaultdict(list)
        with (input_dir / filename).open(newline="") as stream:
            for row in csv.DictReader(stream):
                grouped[int(row["threads"])].append(row)
        series = []
        for callers in THREADS:
            rows = grouped[callers]
            us = [int(row["submission_ns"]) / 1000 for row in rows]
            ok = sum(row["status"] == "0" for row in rows)
            series.append((median(us), quantiles(us, n=100, method="inclusive")[94],
                           100 * ok / len(rows)))
        hosts[name] = list(zip(*series))
    return hosts


def read_qemu(logs):
    counts = []
    for target in TARGETS:
        log = (logs / f"{target}.log").read_text()
        if target == "virt64":
            formal = re.search(r"AIRTOS_RTTHREAD_FORMAL loader_cases=(\d+) loader_failures=0 schedule_cases=(\d+) schedule_failures=0", log)
            coherency = re.search(r"AIRTOS_RTTHREAD_COHERENCY cases=(\d+) negative=\d+ failures=0", log)
            assert formal and coherency and "AIRTOS_RTTHREAD_FORMAL_PASS machine=virt64" in log
            counts.append(tuple(map(int, (*formal.groups(), coherency[1]))))
        else:
            passage = re.search(rf"AIRTOS_ARM_FORMAL_PASS machine={target} loader_cases=(\d+) schedule_cases=(\d+) coherency_cases=(\d+) failures=0", log)
            assert passage, target
            counts.append(tuple(map(int, passage.groups())))
    assert len(set(counts)) == 1, "Per-target suite sizes differ"
    return counts


def heading(fig, x, y, letter, title, subtitle):
    fig.text(x, y, f"({letter})  {title}", va="top", fontweight="bold", fontsize=9.1)
    fig.text(x, y - .034, subtitle, va="top", color=GRAY, fontsize=7.7, linespacing=1.18)


def call_axis(ax):
    ax.set_xticks(range(len(THREADS)), THREADS)
    ax.set_xlim(-.15, 3.2)
    ax.set_xlabel("Concurrent callers")


def draw(artifact, out):
    proof = artifact / "evidence/platforms"
    logs = proof / "figure5_logs"
    board = json.loads((proof / "k230_summary.json").read_text())
    hosts = read_hosts(artifact / "code/experiments/event_replay/inputs")
    qemu = read_qemu(logs)
    with (proof / "renode_e1.csv").open(newline="") as stream:
        replay = list(csv.DictReader(stream))
    policies = ("eager", "domain_drain", "lease_hold")
    subsets = [[r for r in replay if r["policy"] == p] for p in policies]
    cases = {r["case_id"] for r in replay}
    assert all(len(part) == len(cases) and {r["case_id"] for r in part} == cases for part in subsets)
    assert all(r["device_log_match"] == r["host_exact_match"] == "1" for r in replay)

    fig = plt.figure(figsize=(6.87, 6.28))
    top, bottom, height = .615, .12, .23
    a = fig.add_axes([.078, top, .18, height])
    b = fig.add_axes([.424, top, .205, height])
    c = fig.add_axes([.742, top, .24, height])
    d = fig.add_axes([.083, bottom, .217, height])
    e = fig.add_axes([.421, bottom, .213, height])
    f = fig.add_axes([.785, bottom, .18, height])

    dma = board["core3"]
    sizes = sorted(map(int, dma["dma_sizes"]))
    times = [dma["dma_sizes"][str(s)]["mean_ns"] / 1000 for s in sizes]
    bandwidth = [s / (t * 1e-6) / (1024 ** 2) for s, t in zip(sizes, times)]
    heading(fig, .015, .98, "a", "K230 DMA transfers",
            f'{dma["dma_failures"]:,} mismatches in {dma["dma_cases"]:,} transfers')
    a.bar(range(4), times, width=.58, facecolor=PALE_NAVY, edgecolor=NAVY)
    a.set(ylim=(0, 810), yticks=[0, 200, 400, 600, 800], ylabel="Mean time (µs)", xlabel="Payload size")
    a.set_xticks(range(4), ["64 B", "256 B", "4 KiB", "64 KiB"], rotation=25, ha="right")
    twin = a.twinx()
    twin.plot(range(4), bandwidth, "-o", color=TEAL, ms=3.7)
    twin.set(ylim=(0, 100), yticks=[0, 50, 100])
    twin.tick_params(axis="y", colors=TEAL)
    twin.spines["right"].set_visible(True)
    twin.spines["right"].set_color(TEAL)
    a.legend(handles=[Patch(facecolor=PALE_NAVY, edgecolor=NAVY, label="Time (µs)"),
                      Line2D([], [], color=TEAL, marker="o", ms=3, label="Rate (MiB/s, right)")],
             loc="lower left", bbox_to_anchor=(-.31, 1.025), ncol=2)

    ops = ["clock", "queue_push_pop", "lease_release", "trace", "simedf", "complete_isr", "load"]
    names = ["Clock", "Queue", "Release", "Trace", "EDF", "ISR", "Load"]
    costs = board["core2"]["control_overhead"]
    records = (logs / "control_overhead.csv").read_text().splitlines()
    batches = defaultdict(list)
    for r in csv.DictReader(line for line in records if line.count(",") == 6):
        batches[r["operation"]].append(int(r["median_ns"]) / 1000)
    heading(fig, .354, .98, "b", "K230 runtime costs", "30 batches × 1,000 calls per operation")
    for i, op in enumerate(ops):
        p99 = costs[op]["max_batch_p99_ns"] / 1000
        b.barh(i, p99, height=.58, color=PALE_NAVY, edgecolor=NAVY, lw=.6)
        b.barh(i, median(batches[op]), height=.58, color=NAVY)
        b.text(p99+.13, i, f"{p99:.2f}", va="center", fontsize=7.1)
    b.set(xlim=(0, 4.65), xticks=[0, 1, 2, 3, 4], xlabel="Time per call (µs)")
    b.set_yticks(range(len(ops)), names)
    b.invert_yaxis()
    b.legend(handles=[Patch(facecolor=NAVY, label="Median"), Patch(facecolor=PALE_NAVY, edgecolor=NAVY, label="Max. batch p99")],
             loc="lower left", bbox_to_anchor=(-.35, 1.025), ncol=2)

    heading(fig, .69, .98, "c", "Renode virtual DMA",
            f"{len(cases)} matched cases per policy")
    for field, offset, face, edge, label in [
        ("resident_changed", -.18, PALE_NAVY, NAVY, "In buffer"),
        ("changed", .18, PALE_TEAL, TEAL, "At read")]:
        counts = [sum(int(row[field]) for row in part) for part in subsets]
        xs = [i + offset for i in range(len(policies))]
        c.bar(xs, counts, .32, color=face, edgecolor=edge, label=label)
        for x, n in zip(xs, counts):
            c.text(x, n+.6, str(n), va="bottom", ha="center", fontsize=7.6)
    c.set(ylim=(0, 19), yticks=[0, 4, 8, 12, 16], ylabel="Cases with changed data")
    c.set_xticks(range(3), ["Eager\nreuse", "Domain\ndrain", "Lease\nhold"])
    c.legend(loc="lower center", bbox_to_anchor=(.5, 1.025), ncol=2)

    heading(fig, .015, .492, "d", "Native submission latency", "All timed calls, including busy returns")
    heading(fig, .354, .492, "e", "Native submission success", "Up to four attempts per call")
    for name, _, color, marker in HOSTS:
        p50, p95, success = hosts[name]
        for values, ls in [(p50, "-"), (p95, "--")]:
            d.plot(range(4), values, linestyle=ls, color=color, marker=marker, ms=4,
                   markerfacecolor=color if ls == "-" else "white", lw=1.35)
        e.plot(range(4), success, color=color, marker=marker, ms=4, label=name)
        e.annotate(f"{success[-1]:.1f}%", (3, success[-1]), xytext=(-2, -11 if marker == "o" else 13),
                   textcoords="offset points", ha="right", fontsize=7.8, color=color)
    d.set_yscale("log")
    d.set(ylim=(.21, 36), ylabel="Submission time (µs, log)")
    d.set_yticks([.3, 1, 3, 10, 30], ["0.3", "1", "3", "10", "30"])
    d.minorticks_off()
    e.set(ylim=(0, 107), yticks=[0, 25, 50, 75, 100], ylabel="Successful calls (%)")
    call_axis(d)
    call_axis(e)
    d.legend(handles=[Line2D([], [], color=GRAY, lw=1.35, label="p50"),
                      Line2D([], [], color=GRAY, lw=1.35, ls="--", label="p95")],
             loc="lower left", bbox_to_anchor=(-.02, 1.03), ncol=2)
    e.legend(loc="lower center", bbox_to_anchor=(.47, 1.03), ncol=2)

    heading(fig, .69, .492, "f", "QEMU firmware replay", "One RV64GC and four Cortex-M targets")
    labels = ["Loader", "Scheduler", "Coherency"]
    for i, (name, checks) in enumerate(zip(labels, qemu[0])):
        f.barh(i, len(qemu), height=.51, color=PALE_TEAL, edgecolor=TEAL)
        f.text(len(qemu)/2, i, f"{checks:,}", ha="center", va="center", color=INK, fontsize=8.1)
    f.set(ylim=(2.65, -.65), xlim=(0, 5.2), xlabel="Targets passing", xticks=range(6))
    f.set_yticks(range(3), labels)
    f.text(.5, 1.085, "Cases per target", transform=f.transAxes, ha="center", fontsize=7.6)
    out.mkdir(parents=True, exist_ok=True)
    fig.savefig(out / "Figure_5.pdf", metadata={"CreationDate": None, "ModDate": None})
    fig.savefig(out / "Figure_5.png", dpi=240)
    plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifact", type=Path, default=Path(__file__).resolve().parent.parent)
    parser.add_argument("--out", type=Path, default=Path.cwd())
    args = parser.parse_args()
    with plt.rc_context({"font.family": "sans-serif", "font.sans-serif": ["Liberation Sans", "DejaVu Sans"],
                         "font.size": 8, "axes.labelsize": 8, "axes.spines.top": False,
                         "axes.spines.right": False, "axes.linewidth": .8, "xtick.labelsize": 7.6,
                         "ytick.labelsize": 7.6, "xtick.major.size": 3, "ytick.major.size": 3,
                         "axes.labelpad": 3, "legend.frameon": False, "legend.fontsize": 7.3,
                         "legend.handlelength": 1.15, "legend.handletextpad": .35, "legend.columnspacing": .7,
                         "legend.borderpad": .1, "text.color": INK, "pdf.fonttype": 42}):
        draw(args.artifact, args.out)

