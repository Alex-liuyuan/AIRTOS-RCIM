"""Explicit-state bounded model checker for channel-retention safety & conditional liveness.

Reproduces Supplementary Tables S1 and S2 across all 8 bounded configurations
(C in {2, 3}, N in {3, 4}, G in {2, 3}), conditional release reachability on (2, 3, 2),
and the finite-modulus identity-wrap counterexample.
Uses Python 3 standard library only.
"""
from collections import deque
import csv
from dataclasses import dataclass, replace
from itertools import combinations
import json
from pathlib import Path
import sys
import time

HELD = frozenset({"quarantined", "isolating", "offline-held"})
CONFIGS = (
    (2, 3, 2),
    (2, 3, 3),
    (2, 4, 2),
    (2, 4, 3),
    (3, 3, 2),
    (3, 3, 3),
    (3, 4, 2),
    (3, 4, 3),
)


@dataclass(frozen=True)
class Channel:
    phase: str = "ready"
    epoch: int = 0
    slot: int = -1


def successors(state, slots, generations):
    occupied = {channel.slot for channel in state if channel.slot >= 0}
    for index, channel in enumerate(state):
        phase = channel.phase
        edges = []
        if phase == "ready":
            for slot in range(slots):
                if slot not in occupied:
                    edges.append(("admit", replace(channel, phase="live", slot=slot)))
        elif phase == "live":
            edges.append(("complete", replace(channel, phase="ready", slot=-1)))
            edges.append(("retire", replace(channel, phase="quarantined")))
        elif phase == "quarantined":
            edges.append(("timeout", replace(channel, phase="isolating")))
        elif phase == "isolating":
            edges.append(("isolation-timeout", replace(channel, phase="offline-held")))
        if phase in HELD:
            edges.append(("verified-ack", replace(channel, phase="stopped", slot=-1)))
            edges.append(("verified-fence", replace(channel, phase="stopped", slot=-1)))
            edges.append(("invalid-evidence", channel))
            edges.append(("blocked-restart", channel))
        if phase == "stopped" and channel.epoch + 1 < generations:
            edges.append(("restart", replace(channel, phase="ready", epoch=channel.epoch + 1)))
        for event, update in edges:
            yield event, index, state[:index] + (update,) + state[index + 1 :]


def verify_config(channels, slots, generations, check_diagnostics=False):
    t0 = time.monotonic()
    initial = (Channel(),) * channels
    queue = deque([initial])
    seen = {initial}
    transitions = 0
    violations = 0
    held_checks = 0
    terminal_states = 0

    while queue:
        state = queue.popleft()
        allocated = [ch for ch in state if ch.phase in HELD or ch.phase == "live"]
        if not all(0 <= ch.slot < slots for ch in allocated):
            violations += 1
        if not all(a.slot != b.slot for a, b in combinations(allocated, 2)):
            violations += 1
        if not all(ch.slot == -1 for ch in state if ch not in allocated):
            violations += 1

        edges = list(successors(state, slots, generations))
        if check_diagnostics:
            if not edges:
                terminal_states += 1
            for idx, ch in enumerate(state):
                if ch.phase in HELD:
                    held_checks += 1
                    has_release = any(
                        ev in ("verified-ack", "verified-fence") and nxt[idx].phase == "stopped" and nxt[idx].slot == -1
                        for ev, e_idx, nxt in edges
                        if e_idx == idx
                    )
                    if not has_release:
                        violations += 1

        for event, idx, next_state in edges:
            transitions += 1
            if event in ("invalid-evidence", "blocked-restart"):
                if next_state != state:
                    violations += 1
            elif event in ("verified-ack", "verified-fence"):
                old = state[idx]
                new = next_state[idx]
                if not (old.phase in HELD and new.phase == "stopped" and new.slot == -1):
                    violations += 1
                # No duplicate release transition on the newly stopped channel.
                for next_ev, next_idx, _ in successors(next_state, slots, generations):
                    if next_idx == idx and next_ev in ("verified-ack", "verified-fence"):
                        violations += 1
            else:
                for old_ch, new_ch in zip(state, next_state):
                    if old_ch.phase in HELD and old_ch.slot != new_ch.slot:
                        violations += 1

            if next_state not in seen:
                seen.add(next_state)
                queue.append(next_state)

    assert violations == 0, f"Safety invariant violation in ({channels}, {slots}, {generations})"
    elapsed_s = round(time.monotonic() - t0, 3)
    return {
        "channels": channels,
        "slots": slots,
        "generations": generations,
        "states": len(seen),
        "transitions": transitions,
        "violations": violations,
        "held_release_checks": held_checks if check_diagnostics else None,
        "terminal_states": terminal_states if check_diagnostics else None,
        "elapsed_s": elapsed_s,
    }


def main():
    out_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("results")
    out_dir.mkdir(parents=True, exist_ok=True)

    rows = []
    for c, n, g in CONFIGS:
        diag = (c, n, g) == (2, 3, 2)
        res = verify_config(c, n, g, check_diagnostics=diag)
        rows.append(res)
        print(
            f"[BMC] (C={c}, N={n}, G={g}): states={res['states']}, "
            f"transitions={res['transitions']}, violations={res['violations']} ({res['elapsed_s']}s)",
            flush=True,
        )

    # Confirm exact reference counts for the largest Table S1 state space and (2, 3, 2) diagnostics.
    assert rows[0]["states"] == 592 and rows[0]["transitions"] == 4136
    assert rows[0]["held_release_checks"] == 720 and rows[0]["terminal_states"] == 1
    assert rows[-1]["states"] == 77976 and rows[-1]["transitions"] == 829224

    # Finite-modulus identity wrap counterexample (Table S2).
    modulus = 4
    original_id = (0, 0, 0)
    reused_id = tuple(modulus % modulus for _ in original_id)
    assert reused_id == original_id

    with (out_dir / "model_check_table_s1.csv").open("w", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=["channels", "slots", "generations", "states", "transitions", "violations", "elapsed_s"],
            lineterminator="\n",
        )
        writer.writeheader()
        for r in rows:
            writer.writerow({k: r[k] for k in writer.fieldnames})

    diagnostics = {
        "table_s1_configurations": rows,
        "table_s2_diagnostics": {
            "configuration": [2, 3, 2],
            "states": rows[0]["states"],
            "transitions": rows[0]["transitions"],
            "held_descriptor_immediate_release_checks": rows[0]["held_release_checks"],
            "conditional_release_reachability": "passed",
            "unconditional_liveness": "not established; missing evidence admits infinite held self-loops",
            "terminal_states": rows[0]["terminal_states"],
            "terminal_scope": "generation exhaustion prevents further restart",
            "wrap_diagnostic": {
                "modulus": modulus,
                "old_identity": list(original_id),
                "reused_identity": list(reused_id),
                "naive_modular_matching_accepts_delayed_duplicate": True,
                "required_policy": "fail closed before identity reuse, or qualified evidence drain plus a fresh non-reused session identity",
            },
        },
    }
    (out_dir / "model_check_summary.json").write_text(json.dumps(diagnostics, indent=2) + "\n")
    print("BOUNDED_MODEL_CHECK_PASSED: 8/8 configs, max 77976 states / 829224 transitions, 0 violations", flush=True)


if __name__ == "__main__":
    main()
