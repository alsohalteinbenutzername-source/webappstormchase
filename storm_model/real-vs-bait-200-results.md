# 200-Row Real vs. Bait Benchmark Results

Evaluation date: 2026-12-02

## Setup

Scored all rows with the current DCAPE-aware StormAnalyzer through
`calculate_manual_storm`. Hazard alerts use the existing score cutoff of 50.
The benchmark CSV forecast-score columns were blank, so all scores below were
calculated from the meteorological inputs rather than read from those columns.
Scores are heuristic indices, not probabilities.

Input files:

- `C:\Users\Praktikant\Downloads\stormanalyzer_200_all_real.csv`
- `C:\Users\Praktikant\Downloads\stormanalyzer_200_all_bait.csv`

Both files contained 200 rows, unique case IDs, populated observation labels,
and populated DCAPE. No forecast-score fields were populated.

## Results

Confusion-matrix order is TP / FP / FN / TN. Metrics are computed separately
for each file and hazard.

| Dataset | Hazard | TP / FP / FN / TN | Accuracy | Precision | Recall | CSI |
|---|---|---:|---:|---:|---:|---:|
| All real | Tornado | 28 / 8 / 21 / 143 | 85.5% | 77.8% | 57.1% | 49.1% |
| All real | Hail | 124 / 19 / 6 / 51 | 87.5% | 86.7% | 95.4% | 83.2% |
| All real | Damaging wind | 161 / 0 / 39 / 0 | 80.5% | N/A* | 80.5% | 80.5% |
| All bait | Tornado | 0 / 0 / 0 / 200 | 100.0% | N/A** | N/A** | N/A** |
| All bait | Hail | 33 / 41 / 7 / 119 | 76.0% | 44.6% | 82.5% | 40.7% |
| All bait | Damaging wind | 32 / 6 / 29 / 133 | 82.5% | 84.2% | 52.5% | 47.8% |

`*` The real file has no observed wind-negative cases, so precision and
specificity cannot be meaningfully assessed from it.

`**` The bait file has no observed tornado-positive cases; 100% accuracy only
measures correct rejection and says nothing about tornado detection.

## DCAPE Ablation: Wind Only

This compares the same scorer with DCAPE omitted versus supplied. Other model
logic and the 50-point cutoff are unchanged.

| Dataset | DCAPE supplied | TP / FP / FN / TN | Accuracy | Precision | Recall |
|---|---|---:|---:|---:|---:|
| All real | No | 94 / 0 / 106 / 0 | 47.0% | N/A* | 47.0% |
| All real | Yes | 161 / 0 / 39 / 0 | 80.5% | N/A* | 80.5% |
| All bait | No | 10 / 6 / 51 / 133 | 71.5% | 62.5% | 16.4% |
| All bait | Yes | 32 / 6 / 29 / 133 | 82.5% | 84.2% | 52.5% |

On the bait file, the DCAPE signal increased wind detections without adding
false alarms. Among its 139 observed wind-negative cases, 133 were correctly
rejected (95.7% specificity).

## Bait Wind Scenario Detail

| Scenario | Cases | Observed wind | TP | FP | FN | TN |
|---|---:|---:|---:|---:|---:|---:|
| BAD_CRITICAL_ANGLE_HODO | 20 | 12 | 7 | 6 | 5 | 2 |
| CAP_BUST_EXTREME_CIN | 25 | 0 | 0 | 0 | 0 | 25 |
| ELEVATED_INVERSION_DCAPE | 20 | 0 | 0 | 0 | 0 | 20 |
| ELEVATED_MUCAPE_NOCTURNAL | 25 | 0 | 0 | 0 | 0 | 25 |
| HIGH_DCAPE_CAPPED | 25 | 0 | 0 | 0 | 0 | 25 |
| HIGH_LCL_VIRGA_MICROBURST | 25 | 25 | 25 | 0 | 0 | 0 |
| SUBFREEZING_FRONTAL_SHEAR | 20 | 7 | 0 | 0 | 7 | 13 |
| TROPICAL_CAPE_LOW_DCAPE | 20 | 0 | 0 | 0 | 0 | 20 |
| WINTER_JET_NO_CAPE | 20 | 17 | 0 | 0 | 17 | 3 |

The six bait wind false alarms were all in `BAD_CRITICAL_ANGLE_HODO`, with
scores just above the cutoff:

- `BAIT_001_BAD_CRITICAL_ANGLE_HODO`: 50.8
- `BAIT_058_BAD_CRITICAL_ANGLE_HODO`: 50.4
- `BAIT_067_BAD_CRITICAL_ANGLE_HODO`: 50.9
- `BAIT_168_BAD_CRITICAL_ANGLE_HODO`: 52.0
- `BAIT_172_BAD_CRITICAL_ANGLE_HODO`: 52.0
- `BAIT_192_BAD_CRITICAL_ANGLE_HODO`: 51.9

The main wind misses in the bait set were the 17 positive `WINTER_JET_NO_CAPE`
cases and 7 positive `SUBFREEZING_FRONTAL_SHEAR` cases. These suggest a
non-convective/synoptic wind pathway may be needed; the current model is
primarily aimed at convective severe wind.

The real set's 39 wind misses include cases such as
`REAL_043_NIKLAS_MUNICH_DE_20150331` (23.2),
`REAL_041_XAVIER_BERLIN_DE_20171005` (23.2),
`REAL_036_KYRILL_SQUALL_NRW_DE_20070118` (23.3), and
`REAL_104_SABINE_BREMEN_SQUALL_DE_20200209` (23.5).

The bait set also produced 41 hail false alarms. Hail-specific tuning should
track this separately rather than weakening the wind gates.

## Interpretation and Future Tuning Notes

- The DCAPE pathway improved wind recall on both files, while the bait-file
  wind false-alarm count stayed at six. This is encouraging evidence that the
  signal is not limited to the earlier synthetic cases.
- The real file labels all 200 rows as observed damaging-wind positives. It
  therefore measures wind recall, not wind specificity or a balanced wind
  accuracy.
- The bait file is not an all-negative event set: it contains 61 observed
  damaging-wind positives and 40 hail positives. Preserve these observation
  labels when interpreting the word "bait."
- A same-date, within-30-km comparison found 22 row-pairs in the real file
  near the previous 14 real-source anchors. There are no exact repeated case
  IDs or full input rows, but some underlying storm events overlap, so this is
  not a fully independent real-world holdout.
- The results do not establish 95% real-world accuracy. Use a larger,
  event-independent sample with verified positive and negative wind cases.
- Future wind work should separate convective downbursts from synoptic and
  cold-season wind events. Candidate additional inputs include forecast gusts,
  sustained near-surface wind, and pressure-gradient/frontal diagnostics.
- Keep the false-alarm cases and the high-DCAPE cap-bust scenarios in any
  regression suite. Do not tune against only missed positives.
