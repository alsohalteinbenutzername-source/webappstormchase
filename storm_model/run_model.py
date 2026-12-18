"""Run StormAnalyzer against a JSON file of manually supplied inputs."""

import argparse
import json
from pathlib import Path

from .calculations import calculate_manual_storm


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="Manual environment input JSON")
    args = parser.parse_args()

    with args.input.open(encoding="utf-8") as input_file:
        values = json.load(input_file)
    if not isinstance(values, dict):
        raise ValueError("The model input must be a JSON object.")

    result = calculate_manual_storm(values)
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
