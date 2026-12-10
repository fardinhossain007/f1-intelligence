# Experimental Red Bull strategy planner

Open **Strategy → Austin → 2026 forecast**. Soft/Soft is an editable opening assumption. Each starting-tyre pair and scenario is calculated on the VM. The browser selects an exported result for both drivers together. Completed races show observed driver stints and stops from the same Strategy bundle.

The Strategy report records the dated inputs, the output paths, the training and race-day cutoffs, and separate retrospective outcomes. The physical model only trains on eligible races before the training cutoff, and only uses 2026 rows with a compound nomination. The race-day adjustment compares matched compound and tyre ages from practice sessions completed before the race-day cutoff. The published grid sets first call. Verified fresh sets are consumed as the simulator builds sequences. Used-set counts are shown, and sets without verified starting age are unavailable in the simulation. The restart scenario assumes a permitted tyre change during suspension after a defined lap with both drivers on the original opening set. The ordinary pit-box constraint still applies to subsequent stops.

The window holds the teammate's target stops fixed and includes candidate laps within one modeled second of the selected plan. A two-stop plan's individual windows are conditional on the tyre order and must be interpreted together. The yellow and rain cases explain the decision without a timed result when sector or crossover inputs are missing. VSC and Safety Car pit losses are hypothetical and apply at the configured lap only. The traffic view uses a seeded race-block bootstrap from historical lap-end gaps. The resulting share compares two fixed candidate plans under the same draws. It is uncalibrated and carries no live-gap estimate. The four race replays are pre-race holdouts. The flag split uses the observed status at the first on-track pit stop. A Monza stop after the red-flag restart can still be green; restart tyre changes are kept in the full actual sequence. Austin's observed outcomes are validation-only and are kept outside the historical training archive.

## Regenerate on the Ubuntu VM

Run from the repository root with the Hadoop environment loaded. Use new HDFS output paths for a new run.

```bash
source ~/f1-hadoop-lab/env.sh
export F1_DASHBOARD_PYTHON="$F1_HADOOP_LAB/spark-venv/bin/python"
export OPENBLAS_NUM_THREADS=2 OMP_NUM_THREADS=2
"$F1_DASHBOARD_PYTHON" -m pip install pandas==2.3.3 pyarrow==22.0.0 scipy==1.16.3 scikit-learn==1.7.2

bash hadoop/run_mapreduce.sh hdfs races \
  /f1/archive/pre-austin-2026-openf1/laps /f1/out/planner-20261209-races
bash hadoop/run_mapreduce.sh hdfs weekend \
  /f1/archive/weekend-briefing-observed-2026/laps.jsonl /f1/out/planner-20261209-weekend

hdfs dfs -mkdir /f1/archive/planner-targets-20261209
hdfs dfs -put data/austin_2026_target.json data/strategy_planner/*.json \
  notebooks/data/*race_day.json notebooks/data/compound_nominations_2026.json \
  /f1/archive/planner-targets-20261209/

bash scripts/refresh_archive_dashboard.sh publish \
  /f1/archive/pre-austin-2026-openf1 /f1/out/planner-20261209-races \
  /f1/archive/weekend-briefing-observed-2026 /f1/out/planner-20261209-weekend/weekend_briefing \
  /f1/archive/planner-targets-20261209 /f1/dashboard/releases/planner-20261209

hdfs dfs -ls /f1/dashboard/releases/planner-20261209
hdfs dfs -get /f1/dashboard/releases/planner-20261209/strategy_report.json
```

On the Mac, pass your SSH host or alias. Set the forwarded SSH port and identity as needed, then reload the dashboard.

```bash
bash scripts/refresh_archive_dashboard.sh pull /f1/dashboard/releases/planner-20261209 YOUR_VM_SSH_HOST
```

For future events, append a dated race-day JSON file to `planner_events.json` and add its opening assumptions and optional scenario inputs under the event ID. Publish the matching `*_target.json` with the same cutoffs. Update the compound nominations with the season's physical codes and archive the normalized race and weekend inputs before running the reducer jobs. HDFS holds the separate JSON outcome evidence for chronological benchmarking. No outcome evidence is required for forecasting a new target.

## Verified release

The Austin dry Soft/Soft pair was Soft → Hard for both drivers. Verstappen targeted lap 26, with a window of laps 21–22 and 24–31. Hadjar targeted lap 23, with a window of laps 19–25 and 27–28. The archive had no eligible prior Austin wet-tyre laps and no Austin qualifying timing feed. The published grid and all three practice summaries were available.

| Method | First-stop MAE, all | Green MAE | Flagged MAE | Exact sequences | First stop inside window |
|---|---:|---:|---:|---:|---:|
| Physical wear | 5.125 laps | 5.8 | 4.0 | 4/8 | 4/8 |
| Previous forecast benchmark | 7.375 laps | 9.6 | 3.667 | 0/8 | 6/8 |
| Published benchmark | 5.625 laps | 7.8 | 2.0 | 4/8 | 6/8 |

The replay covers Monza, Baku, Singapore and Austin, with five green-flag stops and three neutralized stops. The benchmark uses the published window midpoint, with a one-lap stagger where needed, and includes published pit-lane alternatives for the applicable drivers. The audit JSON contains every driver and race. The new planner remains Experimental because it covers fewer actual stop laps and has higher neutralized-stop error than the published benchmark.

## Pirelli and sector pace release

The Pirelli section reads the dated inventory, nomination and reference windows from the HDFS target inputs. Sequence matches are attached to plans on the VM. The published article timestamp belongs to the reference windows. The set sheet does not supply its own timestamp.

The pace reducer emits `strategy_sector` groups by session, team, nominal compound, tyre age and five-lap race phase. The independent counts and medians for S1, S2 and S3 retain clean laps with incomplete sector timings. The sector model matches the physical nomination, then fits nonnegative linear wear after centering within team, race and phase. Its fresh-set reference is modeled at age one. The sector curves reset on the lap after the stop, and unsupported ages or sectors remain blank. The sector model does not estimate absolute pace. Scored scenarios show the revised dry stints without spreading pit loss, traffic or flag-time adjustments across sectors.

### Practice-adjusted sector release

The Weekend Briefing reducer now keeps sector medians and counts by driver, stint, compound and tyre age. Practice comparisons use valid timed laps from within the same stint and require three distinct ages spanning at least three laps of age. The reducer removes laps more than two seconds slower than the median of the quicker half of the same stint. Historical practice is downweighted to 10% of race timing weight. The target weekend's practice can adjust the slope for each compound and sector when at least three runs from two drivers provide 12 timings. The local blend is capped at 35% and the change is capped at 0.006 seconds per sector per lap of tyre age. Fuel load, run programme and track evolution can still affect practice timing. Target practice must finish before the race-day evidence cutoff. The default uses practice only where it improves the chronological race holdouts. The practice-adjusted comparison lets users inspect all supported adjustments. These same holdouts inform the default, so they are not an independent test of that selection. The race training cutoff and dry-strategy simulator are unchanged.

The publish job reads those practice summaries from `/f1/out/weekend-practice-wear-filtered-20261209/weekend_briefing` and the race sector summaries from `/f1/out/planner-sector-20261209-races`. To reproduce the practice-adjusted release, normalize the same downloaded weekend feeds and publish to a fresh HDFS path.

The filtered model uses 4,931 practice timings per sector from 39 sessions across all 17 earlier weekends, plus 432 timings per sector across Austin FP1–FP3. Over four chronological race holdouts, the practice-adjusted MAE was 0.1984 s in S1, 0.2922 s in S2 and 0.2723 s in S3. The race-only scores below were slightly lower in every sector. The race-only and practice-adjusted curves and validation details are retained in the release data for analysis.

```bash
.venv/fastf1-online/bin/python data/prepare_weekend_briefing.py \
  --source "$HOME/Downloads/F1 Strategy Lab/weekend_data" --source hadoop/out/weekend-sprints \
  --observed-source "$HOME/Downloads/F1 Strategy Lab/practice_2026" --output hadoop/out/weekend-practice-wear
```

Copy the three normalized JSONL files to the VM, then run these commands from the repository root on the VM.

```bash
source ~/f1-hadoop-lab/env.sh
export F1_DASHBOARD_PYTHON="$F1_HADOOP_LAB/spark-venv/bin/python"
hdfs dfs -mkdir /f1/archive/weekend-practice-wear-20261209
hdfs dfs -put hadoop/out/weekend-practice-wear/*.jsonl /f1/archive/weekend-practice-wear-20261209/
bash hadoop/run_mapreduce.sh hdfs weekend \
  /f1/archive/weekend-practice-wear-20261209/laps.jsonl /f1/out/weekend-practice-wear-filtered-20261209
bash scripts/refresh_archive_dashboard.sh publish \
  /f1/archive/pre-austin-2026-openf1 /f1/out/planner-sector-20261209-races \
  /f1/archive/weekend-practice-wear-20261209 /f1/out/weekend-practice-wear-filtered-20261209/weekend_briefing \
  /f1/archive/planner-targets-20261209 /f1/dashboard/releases/planner-practice-wear-filtered-20261209
```

```bash
bash scripts/refresh_archive_dashboard.sh pull /f1/dashboard/releases/planner-practice-wear-filtered-20261209 YOUR_VM_SSH_HOST
```

### Original race-only sector results

Training includes 15,094 timings per sector across 17 races before October 23, 2026 at 00:00 UTC. Each of the last four races was tested using only earlier races, with 3,253 held-out timings per sector. MAE measures count-weighted error in centered sector pace, against a historical median by physical compound without tyre age.

| Sector | Model MAE | Baseline MAE |
|---|---:|---:|
| S1 | 0.1975 s | 0.1987 s |
| S2 | 0.2914 s | 0.2792 s |
| S3 | 0.2714 s | 0.2720 s |

### Regenerate the sector release

From the repository root on the Ubuntu VM, use the existing Python environment and the already published Weekend Briefing reducers and dated target inputs. Use new output and release directories for a repeat run.

```bash
source ~/f1-hadoop-lab/env.sh
export F1_DASHBOARD_PYTHON="$F1_HADOOP_LAB/spark-venv/bin/python"
export OPENBLAS_NUM_THREADS=2 OMP_NUM_THREADS=2
bash hadoop/run_mapreduce.sh hdfs races \
  /f1/archive/pre-austin-2026-openf1/laps /f1/out/planner-sector-20261209-races
bash scripts/refresh_archive_dashboard.sh publish \
  /f1/archive/pre-austin-2026-openf1 /f1/out/planner-sector-20261209-races \
  /f1/archive/weekend-briefing-observed-2026 /f1/out/planner-20261209-weekend/weekend_briefing \
  /f1/archive/planner-targets-20261209 /f1/dashboard/releases/planner-sector-20261209
```

```bash
bash scripts/refresh_archive_dashboard.sh pull /f1/dashboard/releases/planner-sector-20261209 YOUR_VM_SSH_HOST
```

## Frozen absolute Austin sector forecast

The publisher can score absolute dry sector times alongside the relative wear curves. The Austin entry in `data/strategy_planner/planner_events.json` selects **Similar races + Austin practice** from the unchanged experiment artifact. The publisher checks the target, both cutoffs and the recorded training race IDs, then uses the prefit coefficients and slopes. Each base plan and scored dry scenario exports `absolute_sector_curves`, keyed by driver, with nominal and physical compound, race lap, tyre age and S1–S3 in seconds. These dry, clean-lap estimates exclude modeled pit, flag and traffic penalties. Unsupported scenarios keep their unavailable state. The pit planner keeps its original inputs. **Simulated sector pace** displays the absolute sector times for the selected opening tyres and scenario. The lap slider inspects S1–S3 for both drivers, and the charts mark tyre changes, pit windows, and the target stops.

The experiment's held-out Austin 2026 race gave the frozen model a Red Bull absolute sector MAE of 0.3756 s, compared with 0.4759 s for the Austin-history fit. Its five-lap pace-change MAE was 0.1915 s, compared with 0.1906 s for Austin history. These are one-race scores conditional on the actual compounds and tyre ages. The existing dashboard wear fit has a different validation target. The fitted practice weight changes the absolute level and leaves the wear slopes unchanged.

Reproduce the frozen-model publication on the VM using the existing reducer outputs and a new HDFS target and release directory.

```bash
source ~/f1-hadoop-lab/env.sh
export F1_DASHBOARD_PYTHON="$F1_HADOOP_LAB/spark-venv/bin/python"
export OPENBLAS_NUM_THREADS=2 OMP_NUM_THREADS=2
target=/f1/archive/planner-absolute-targets-20261210
hdfs dfs -cp /f1/archive/planner-targets-20261209 "$target"
hdfs dfs -put -f data/strategy_planner/planner_events.json \
  data/strategy_planner/austin_2026_frozen_sector_models.json "$target"/
bash scripts/refresh_archive_dashboard.sh publish \
  /f1/archive/pre-austin-2026-openf1 /f1/out/planner-sector-20261209-races \
  /f1/archive/weekend-practice-wear-20261209 /f1/out/weekend-practice-wear-filtered-20261209/weekend_briefing \
  "$target" /f1/dashboard/releases/planner-absolute-20261210
```

Sync the release on the Mac to inspect the new fields in `dashboard/data/published/strategy_report.json`.

```bash
bash scripts/refresh_archive_dashboard.sh pull /f1/dashboard/releases/planner-absolute-20261210 YOUR_VM_SSH_HOST
```
