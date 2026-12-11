# A Post-Reset Lifecycle Contract for Shared Resources and Deadline-Aware Admission in Industrial Edge Systems

中文题名：工业边缘系统中复位后共享资源的生命周期契约与截止期感知准入

This repository contains the C11 runtime, the replay inputs and the platform records used in the study. Version v1.0.1 accompanies the manuscript. The source images for the detector trials are available from [MVTec AD](https://www.mvtec.com/research-teaching/datasets/mvtec-ad) under CC BY-NC-SA 4.0. The MIT license in this repository covers the software.

## Quick start

Run these commands from a checkout of the v1.0.1 tag. The portable benchmark requires Linux x86-64, GCC, Bash and Python 3. The table and figure commands use Python 3.10 or newer. NumPy and Matplotlib are needed for the archived table intervals and plots.

```bash
bash code/run
uv run --no-project --with numpy python code/experiments/summarize_table1.py
python3 code/experiments/replay_shared_pool.py
uv run --no-project --with numpy --with matplotlib python figures/build_figure4.py --out output
uv run --no-project --with numpy --with matplotlib python figures/build_figure5.py --out output
```

## Reproduce the results

The C11 runtime, state checker, litmus cases and portable benchmark are in code/. From the archive root run `bash code/run` on Linux with GCC and Python 3. The default benchmark is a reduced workload.

For the additional event-timed results in Sections 5.2 and 5.4 and Figure 3(d–f), use Python 3.10 or later and run `python3 code/experiments/event_replay/run_rcim_major_revision_experiments.py`. Its inputs/ directory contains derived service-time, decision, contention and burst records. The output is rcim_major_revision_experiments.json beside the script. R1 varies service times, R2 imposes confirmation skew, R3 compares admission and overrun handling, and R4 summarizes the image integrity trials. The B timescale in R1–R3 scales the A samples to the measured B median. Replay source and inputs are redistributable derived records. Original MVTec images are available from the dataset provider.

Table 1 uses the matched trace counts in evidence/replay/table1_A.csv.gz and table1_B.csv.gz. Each row gives all arrivals, timely decisions (OT) and correct timely decisions (COT) for one policy run. The two files contain 4,320 trace pairs per host. With NumPy installed, run python3 code/experiments/summarize_table1.py to print the 13 rows for each host, including pointwise paired intervals. The detector measurements used for the host medians and linearly interpolated p99 values are in evidence/replay/metal_nut_service.csv. Frozen C11 nominal intervals are 64.318 ms and 55.276 ms.

For Table 2, run python3 code/experiments/replay_shared_pool.py. It reads the 200 archived Profile B request traces and writes shared_pool_counts.csv beside them in evidence/replay/. Each policy sees 120 requests per trace. The per-channel policy releases both buffers at the channel confirmation. Split release advances one of the two buffers on every faulted channel to 20 ms. The diagnostic split_one_only advances just one buffer across the entire pool. Domain+2 adds two shared slots. Protected-copy adds two dedicated capture slots per camera and charges the isolated median copy time of 0.2481 ms. Four policy results are checked per trace against policy_traces.csv. In that earlier archive per_lease means that the two buffers share their channel confirmation. Historical code/data/revision_baselines_summary.json used scaled A service times and the same per-channel split schedule. The final shared-pool comparison uses measured B request costs for every policy. The first block of Table 2 uses a separate C11 matched-seed replay with the counts in matched_provisioning.csv.

To redraw Figure 4, run python3 figures/build_figure4.py --out output with NumPy and Matplotlib. Panel (a) reads the policy-specific means for expansion and protected copy from summary.csv and checks them against the replay. Panel (b) uses the persistent-hold series. Panel (c) uses the nine size-by-writer conditions in concurrent_copy.json. Each has 256 timed copies. Tables and text report percentage-point differences computed before rounding. Hardware and baseline summaries in the paper use previously collected observations. Re-running the event-timed experiment does not repeat physical measurements.

## Archived platform evidence

The evidence/platforms/ directory contains the four per-case deadline-ablation CSVs, the scheduler source digest, K230 measurements, native Linux/Windows contention summaries, the QEMU matrix configuration and Renode host/device comparisons. Each QEMU target uses the same input corpus. The Renode workload has 48 distinct cases and three policy runs per case. The host contention inputs are distributed under code/experiments/event_replay/inputs/.

## Redrawing main-text Figure 5

From the extracted artifact root, run `python3 figures/build_figure5.py --out output` with Python 3 and Matplotlib installed. This creates a vector PDF and a PNG from the archived records. Panels (a,b) use K230 board summaries and batch medians. The original K230 DMA and control logs are in evidence/platforms/figure5_logs/. Panel (c) counts the resident_changed and changed fields of renode_e1.csv for each policy. Panels (d,e) use every timed call in the two native contention CSVs and interpolate percentiles linearly. Panel (f) reads the five QEMU system-mode completion logs under figure5_logs/. Each target used the same corpus. The RV64 user-mode reference is a separate test.

Figure 4 was rendered with Matplotlib 3.10.6 and Figure 5 with Matplotlib 3.11.2.

The K230 and native timing records are archived observations. The QEMU matrix configuration records the original build environment and expects the external firmware source tree and test corpus for a new firmware build. The distributed completion logs can be used directly to check the counts in Figure 5(f).
