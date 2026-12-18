import json
from pathlib import Path
import subprocess
import sys
import unittest


class StormModelCliTests(unittest.TestCase):
    def test_runs_standalone_manual_example(self) -> None:
        project_root = Path(__file__).resolve().parents[1]
        input_path = project_root / "storm_model" / "inputs" / "manual_example.json"

        completed = subprocess.run(
            [
                sys.executable,
                "-m",
                "storm_model.run_model",
                str(input_path),
            ],
            cwd=project_root,
            check=True,
            capture_output=True,
            text=True,
        )

        result = json.loads(completed.stdout)
        self.assertIn("risk", result)
        self.assertIn("tornado", result)


if __name__ == "__main__":
    unittest.main()
