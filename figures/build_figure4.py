"""Redraw Figure 4 from the archived requests, policy results and copy timings."""
import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path

import matplotlib as mpl
import matplotlib.pyplot as plt
import numpy as np

from figure4_style import (
    CELL_RC, GRAY_DARK, GRAY_LIGHT, NAVY_DARK, NAVY_LIGHT,
    ORANGE_DARK, ORANGE_SOFT, TEAL_DARK, TEAL_LIGHT, PLUM_DARK, PLUM_LIGHT,
    style_axis, add_regime_span, add_bracket,
)


def build(out):
    data = Path(__file__).resolve().parents[1] / 'evidence' / 'replay'
    totals = defaultdict(int)
    arrivals = defaultdict(int)
    with (data / 'shared_pool_counts.csv').open() as stream:
        for row in csv.DictReader(stream):
            key = int(row['cameras']), row['policy']
            totals[key] += int(row['correct_on_time'])
            arrivals[key] += int(row['arrivals'])
    base_lookup = {k: 100 * n / arrivals[k] for k, n in totals.items()}
    with (data / 'summary.csv').open() as stream:
        for row in csv.DictReader(stream):
            if row['policy'] in ('domain_plus2', 'protected_copy'):
                key = int(row['cameras']), row['policy']
                archived = float(row['mean_delivery_percent'])
                assert abs(base_lookup[key] - archived) < 1e-8
                base_lookup[key] = archived
    pers = json.loads((data / 'persistent_faults_summary.json').read_text())
    pcopy = json.loads((data / 'concurrent_copy.json').read_text())
    pc_lookup = {(c["bytes"], c["writers"]): (c["p50_ns"] / 1e6, c["p99_ns"] / 1e6) for c in pcopy["conditions"]}

    with mpl.rc_context(CELL_RC):
        fig = plt.figure(figsize=(6.87, 3.35))
        gs = fig.add_gridspec(1, 3, left=0.078, right=0.985, top=0.715, bottom=0.185,
                              width_ratios=[1.42, 0.92, 1.02], wspace=0.33)
        ax_a = fig.add_subplot(gs[0, 0])
        ax_b = fig.add_subplot(gs[0, 1])
        ax_c = fig.add_subplot(gs[0, 2])

        # ---- (a) Multi-Camera Primary Baselines (Per-channel elevated!) ----
        groups = [("8 cam / 4 flt\n(47.5 MiB base)", 8), ("16 cam / 8 flt\n(94.9 MiB base)", 16)]
        pols = [
            ("domain",        "Domain-drain",       GRAY_LIGHT, GRAY_DARK),
            ("per_channel",   "Per-channel", ORANGE_SOFT, ORANGE_DARK),
            ("split_each", "Per-lease (split)",  NAVY_LIGHT, NAVY_DARK),
            ("domain_plus2",        "Domain +2 slots",  TEAL_LIGHT, TEAL_DARK),
            ("protected_copy",      "Copy ($3\\times$ mem)", PLUM_LIGHT, PLUM_DARK),
        ]
        x_g = np.arange(2, dtype=float)
        bw = 0.145
        offs = np.array([-2.0, -1.0, 0.0, 1.0, 2.0]) * (bw + 0.022)

        for pi, (pkey, plbl, fc, ec) in enumerate(pols):
            vals = [base_lookup[nc, pkey] for _, nc in groups]
            ax_a.bar(x_g + offs[pi], vals, bw, color=fc, edgecolor=ec, lw=0.95, label=plbl)
            for gi, v in enumerate(vals):
                if pkey == "domain":
                    ax_a.text(x_g[gi] + offs[pi], v + 0.7, f"{v:.1f}", ha="center", va="bottom",
                              fontsize=7.0, color=GRAY_DARK, fontweight="bold")
                elif pkey == "per_channel":
                    ax_a.text(x_g[gi] + offs[pi], v + 0.7, f"{v:.1f}", ha="center", va="bottom",
                              fontsize=7.0, color=ORANGE_DARK, fontweight="bold")
                elif pkey == "split_each":
                    ax_a.text(x_g[gi] + offs[pi] + 0.05, v + 0.7, f"{v:.1f}", ha="center", va="bottom",
                              fontsize=7.0, color=NAVY_DARK, fontweight="bold")

        # Brackets: Domain -> Per-channel (+12.5/+12.1) and Per-channel -> Per-lease (+0.8)
        for gi, (_, nc) in enumerate(groups):
            v_dom = base_lookup[(nc, "domain")]
            v_ch = base_lookup[(nc, "per_channel")]
            v_pl = base_lookup[(nc, "split_each")]
            add_bracket(ax_a, x_g[gi] + offs[0], x_g[gi] + offs[1], 97.2, 0.9,
                        f"+{v_ch - v_dom:.1f}", color=ORANGE_DARK, fontsize=7.0)
            add_bracket(ax_a, x_g[gi] + offs[1], x_g[gi] + offs[2], 103.0, 0.9,
                        f"+{v_pl - v_ch:.1f}", color=NAVY_DARK, fontsize=7.0)

        ax_a.set_xticks(x_g)
        ax_a.set_xticklabels([g[0] for g in groups], fontsize=7.3)
        ax_a.set_xlim(-0.52, 1.52)
        ax_a.set_ylim(72, 111.5)
        ax_a.set_yticks([75, 85, 95])
        ax_a.set_ylabel("Correct on-time (%)")
        ax_a.legend(loc="lower center", ncol=2, fontsize=7.0, columnspacing=0.45,
                    handlelength=0.95, handletextpad=0.25, bbox_to_anchor=(0.50, 1.01))
        style_axis(ax_a, letter="(a)", title="Multi-Camera Baselines", letter_x=-0.16, letter_y=1.28, title_pad=38.0)

        # ---- (b) Persistent Offline-Held Slots ----
        xs = np.array([d["held"] for d in pers], dtype=float)
        ys = np.array([d["mean_delivered_percent"] for d in pers], dtype=float)

        add_regime_span(ax_b, 6.5, 8.75, "$N_{\\mathrm{free}}\\leq 1$",
                        divider_x=6.5, label_y=0.97, label_x=7.50)
        ax_b.plot(xs, ys, color=NAVY_DARK, lw=1.75, zorder=3)
        ax_b.scatter(xs[:7], ys[:7], s=26, color=NAVY_DARK, edgecolor="#FFFFFF", lw=0.45, zorder=4)
        ax_b.scatter(xs[7:], ys[7:], s=30, color=ORANGE_DARK, edgecolor="#FFFFFF", lw=0.45, zorder=5)
        ax_b.text(3.0, 96.8, "93.0%", ha="center", va="bottom",
                  fontsize=7.6, fontweight="bold", color=NAVY_DARK)
        ax_b.text(6.35, 85.0, "88.9%", ha="right", va="center",
                  fontsize=7.5, fontweight="bold", color=ORANGE_DARK)
        ax_b.text(7.50, 10.5, "0.0%", ha="center", va="bottom",
                  fontsize=7.5, fontweight="bold", color=ORANGE_DARK)

        ax_b.set_xticks([0, 2, 4, 6, 7, 8])
        ax_b.set_xlim(-0.35, 8.75)
        ax_b.set_ylim(-3, 108)
        ax_b.set_yticks([0, 25, 50, 75, 100])
        ax_b.set_xlabel("Offline-held slots (of 8)")
        ax_b.set_ylabel("Correct on-time (%)")
        style_axis(ax_b, letter="(b)", title="Persistent Holds", letter_x=-0.22, letter_y=1.28, title_pad=38.0)

        # ---- (c) Protected-Copy Concurrent Latency ----
        sizes = [(150528, "$224^2$"), (6220800, "$1920\\times 1080$"), (24883200, "$3840\\times 2160$")]
        w_styles = [
            (0, "0 writers", GRAY_LIGHT, GRAY_DARK),
            (1, "1 writer",  TEAL_LIGHT, TEAL_DARK),
            (4, "4 writers", PLUM_LIGHT, PLUM_DARK),
        ]
        x_s = np.arange(3, dtype=float)
        wb = 0.23
        offs_c = np.array([-1.0, 0.0, 1.0]) * (wb + 0.025)

        for wi, (nw, wlbl, fc, ec) in enumerate(w_styles):
            p50s = [pc_lookup[(bsz, nw)][0] for bsz, _ in sizes]
            p99s = [pc_lookup[(bsz, nw)][1] for bsz, _ in sizes]
            ax_c.bar(x_s + offs_c[wi], p50s, wb, color=fc, edgecolor=ec, lw=1.0, label=wlbl)
            for si, (m50, m99) in enumerate(zip(p50s, p99s)):
                xc = x_s[si] + offs_c[wi]
                ax_c.plot([xc, xc], [m50, m99], color=ec, lw=1.15, zorder=5)
                ax_c.plot([xc - 0.065, xc + 0.065], [m99, m99], color=ec, lw=1.15, zorder=5)

        ax_c.text(1.0 + offs_c[2] + 0.02, 1.48, "0.31/0.86", ha="center", va="bottom",
                  fontsize=7.0, color=PLUM_DARK, fontweight="bold")
        ax_c.text(2.0 + offs_c[2] - 0.08, 4.5, "2.59/3.61", ha="center", va="bottom",
                  fontsize=7.0, color=PLUM_DARK, fontweight="bold")

        ax_c.set_yscale("log")
        ax_c.set_xticks(x_s)
        ax_c.set_xticklabels(["$224\\times$\n$224$", "$1920\\times$\n$1080$", "$3840\\times$\n$2160$"], fontsize=7.3)
        ax_c.set_xlim(-0.52, 2.52)
        ax_c.set_ylim(0.001, 22.0)
        ax_c.set_yticks([0.001, 0.01, 0.1, 1.0, 10.0])
        ax_c.set_yticklabels(["$10^{-3}$", "0.01", "0.1", "1", "10"])
        ax_c.set_xlabel("Packed RGB frame size")
        ax_c.set_ylabel("Copy latency (ms)")
        ax_c.legend(loc="upper left", ncol=1, fontsize=7.0, handlelength=1.0,
                    handletextpad=0.30, labelspacing=0.18, bbox_to_anchor=(0.0, 1.02))
        style_axis(ax_c, letter="(c)", title="Protected-Copy Latency", letter_x=-0.22, letter_y=1.28, title_pad=38.0)

        out.mkdir(parents=True, exist_ok=True)
        fig.savefig(out / 'Figure_4.pdf', metadata={'CreationDate': None, 'ModDate': None})
        plt.close(fig)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--out', type=Path, default=Path('output'))
    build(parser.parse_args().out)
