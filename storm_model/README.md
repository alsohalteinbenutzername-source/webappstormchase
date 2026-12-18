# StormAnalyzer prototype model

StormAnalyzer is a prototype severe-weather forecast post-processor. It
consumes meteorological fields from an upstream forecast provider, derives
selected diagnostics, and applies heuristic scoring to estimate storm and
hazard potential.

It is **not a numerical weather prediction (NWP) model**: it does not initialize
an atmosphere, assimilate observations, or integrate atmospheric equations.
The atmospheric forecast comes from ICON-D2/Open-Meteo in the integrated
StormChase workflow. A proto NWP in a sense even.

## Folder contents

- `stormanalyzer.py`: storm-risk and hazard scoring and general-weather signals.
- `calculations.py`: forecast-profile diagnostics and manual-input workflow.
- `severe_parameters.py`: effective-layer STP/SCP profile calculations.
- `inputs/manual_input.schema.json`: required standalone input shape and units.
- `inputs/manual_example.json`: synthetic example, not a real forecast.
- `run_model.py`: command-line runner for a manually supplied input object.
- `real-vs-bait-200-results.md`: scored results and caveats for the 200-row real and bait datasets.


## Run a manual analysis

From the StormChase project root:

```powershell
python -m pip install -r storm_model\requirements.txt
python -m storm_model.run_model storm_model\inputs\manual_example.json
```

Use the schema as the input contract. Shear values `high_shear` and
`low_shear` are knots; near-surface and effective bulk wind differences are
m/s. Temperatures and lapse rates are °C and °C/km; heights are metres AGL;
CAPE/CIN are J/kg; SRH is m²/s²; humidity is percent. The `lfc` value 6000 m
is the internal sentinel meaning no LFC was found. Values are already-derived
environment diagnostics—this manual interface does not convert or infer units.

## Integrated forecast inputs

The integrated outlook path consumes hourly ICON-D2 fields published in the
shared daily grid, or an Open-Meteo fallback. The calculation requires
time-aligned CAPE, CIN, surface temperature/dew point/humidity/pressure,
pressure-level temperature, humidity, geopotential height, winds at 925, 850,
700, and 500 hPa, and 10 m and 180 m winds. Surface elevation is also needed to
convert geopotential heights to AGL. Feed values use source units (normally
wind km/h and degrees, temperature °C, heights m, CAPE/CIN J/kg, precipitation
mm). A profile must reach at least 3 km AGL. The model calculates storm motion,
shear and helicity, and estimates surface-parcel 0–3 km CAPE and LFC if absent.

## Outputs and limitations

Outputs include an overall risk score, tornado/hail/wind sub-scores, storm
type and supporting diagnostics. These are heuristic signals, not calibrated
probabilities, official warnings, or a replacement for expert assessment.
Forecast input errors, spatial/vertical resolution, approximations and scoring
thresholds all affect results. Do not use this prototype for life-safety
decisions; follow official warnings and emergency guidance.

The scorer includes a low-topped rotating-storm signal, an elevated-hail path
when MUCAPE, mixed-layer CIN and effective inflow base are supplied, strongly
capped-surface attenuation, and a dry-boundary-layer wind proxy. DCAPE is an
optional manual input; when supplied, gated DCAPE signals add downburst wind
potential, including low-CAPE and dry heat-burst profiles. A precomputed
`dcape` hourly field is also accepted by the integrated calculation path, but
the current forecast providers do not supply or derive it, so their live
forecasts continue without DCAPE unless the upstream data includes that field.

The DCAPE cutoffs and wind-score increment are experimental and tuned against
the supplied synthetic adversarial benchmark. They are not calibrated
probabilities or validated real-world forecast rules. The manual calculator
supplies elevated-hail diagnostics from its required inputs; the integrated
hourly path does not currently derive those effective-layer diagnostics.

## Tests

Run the relevant checks from the project root:

```powershell
python -m unittest discover -s tests -p "test_calculations.py"
python -m unittest discover -s tests -p "test_severe_parameters.py"
python -m unittest discover -s tests -p "test_storm_model.py"
```
