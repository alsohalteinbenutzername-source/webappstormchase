from datetime import datetime
import math
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

from calculations import (
    calculate_best_day_window,
    calculate_environment,
    calculate_low_level_buoyancy_metrics,
    calculate_manual_storm,
    calculate_storm_motion_features,
)
from stormanalyzer import analyze_storm


class CalculateManualStormTests(unittest.TestCase):
    def setUp(self) -> None:
        self.values = {
            "cape": 2000,
            "high_shear": 35,
            "low_shear": 20,
            "dewpoint": 18,
            "srh": 150,
            "cin": -50,
            "lcl": 1000,
            "humidity": 70,
            "temperature": 30,
            "lapse": 6.5,
            "srh_0_1km": 150,
            "srh_0_3km": 250,
            "srh_efficiency": 0.6,
            "shear_0_500m": 10,
            "critical_angle": 90,
            "low_level_lapse": 6.5,
            "cape_0_3km": 300,
            "lfc": 800,
            "mlcape": 1500,
            "mllcl": 800,
            "mlcin": -50,
            "mucape": 1500,
            "effective_srh": 150,
            "effective_bwd": 20,
            "effective_base_height": 0,
        }

    def test_calculates_manual_values_with_stormanalyzer(self) -> None:
        expected = analyze_storm(
            self.values["cape"],
            self.values["high_shear"],
            self.values["low_shear"],
            self.values["dewpoint"],
            self.values["srh"],
            self.values["cin"],
            self.values["lcl"],
            self.values["humidity"],
            self.values["temperature"],
            self.values["lapse"],
            **{
                key: self.values[key]
                for key in (
                    "srh_0_1km",
                    "srh_0_3km",
                    "srh_efficiency",
                    "shear_0_500m",
                    "critical_angle",
                    "low_level_lapse",
                    "cape_0_3km",
                    "lfc",
                )
            },
        )
        expected["stp"] = 1.0
        expected["scp"] = 4.5

        self.assertEqual(calculate_manual_storm(self.values), expected)

    def test_passes_low_level_profile_values_to_stormanalyzer(self) -> None:
        profile = {
            "srh_0_1km": 400,
            "srh_0_3km": 450,
            "srh_efficiency": 0.8,
            "shear_0_500m": 12,
            "critical_angle": 90,
            "low_level_lapse": 6.0,
            "cape_0_3km": 250,
            "lfc": 500,
        }
        expected = analyze_storm(
            self.values["cape"],
            self.values["high_shear"],
            self.values["low_shear"],
            self.values["dewpoint"],
            self.values["srh"],
            self.values["cin"],
            self.values["lcl"],
            self.values["humidity"],
            self.values["temperature"],
            self.values["lapse"],
            **profile,
        )
        expected["stp"] = 1.0
        expected["scp"] = 4.5

        self.assertEqual(calculate_manual_storm({**self.values, **profile}), expected)

    def test_detects_low_topped_tornado_environment(self) -> None:
        values = {
            **self.values,
            "cape": 857,
            "high_shear": 27.3,
            "low_shear": 18,
            "dewpoint": 14,
            "srh": 177,
            "cin": -9,
            "lcl": 612,
            "humidity": 73,
            "temperature": 19,
            "lapse": 7.9,
            "srh_0_1km": 177,
            "srh_0_3km": 300,
            "srh_efficiency": 0.8,
            "shear_0_500m": 12.9,
            "critical_angle": 89,
            "low_level_lapse": 8.8,
            "cape_0_3km": 230,
            "lfc": 745,
        }

        self.assertGreaterEqual(calculate_manual_storm(values)["tornado"], 50)

    def test_uses_elevated_mucape_for_hail_scoring(self) -> None:
        values = {
            **self.values,
            "cape": 69,
            "high_shear": 52.5,
            "low_shear": 29.8,
            "dewpoint": 13,
            "srh": 340,
            "cin": -167,
            "lcl": 981,
            "humidity": 68,
            "temperature": 19,
            "lapse": 8.1,
            "srh_0_1km": 340,
            "srh_0_3km": 400,
            "srh_efficiency": 0.7,
            "shear_0_500m": 17.8,
            "critical_angle": 88.5,
            "low_level_lapse": 4.3,
            "cape_0_3km": 10,
            "lfc": 3092,
            "mlcape": 306,
            "mllcl": 1236,
            "mlcin": -167,
            "mucape": 2518,
            "effective_bwd": 52.5,
            "effective_base_height": 1731,
        }
        without_elevated_base = {
            **values,
            "effective_base_height": 0,
        }

        elevated = calculate_manual_storm(values)
        surface_based = calculate_manual_storm(without_elevated_base)

        self.assertGreaterEqual(elevated["hail"], 50)
        self.assertGreater(elevated["hail"], surface_based["hail"])

    def test_damps_hail_and_wind_with_a_strong_cap_and_no_surface_cape(self) -> None:
        values = {
            **self.values,
            "cape": 3131,
            "high_shear": 43.8,
            "low_shear": 23.1,
            "dewpoint": 19,
            "srh": 240,
            "cin": -227,
            "lcl": 1896,
            "humidity": 41,
            "temperature": 34,
            "lapse": 7.8,
            "srh_0_1km": 240,
            "srh_0_3km": 400,
            "srh_efficiency": 0.7,
            "shear_0_500m": 13.7,
            "critical_angle": 89,
            "low_level_lapse": 8.5,
            "cape_0_3km": 17,
            "lfc": 4432,
            "mlcape": 2490,
            "mllcl": 2143,
            "mlcin": -238,
            "mucape": 3338,
            "dcape": 1500,
            "effective_bwd": 43.8,
            "effective_base_height": 0,
        }

        analysis = calculate_manual_storm(values)

        self.assertLess(analysis["hail"], 50)
        self.assertLess(analysis["wind"], 50)

    def test_detects_dry_downburst_wind_environment(self) -> None:
        values = {
            **self.values,
            "cape": 2585,
            "high_shear": 31,
            "low_shear": 16,
            "dewpoint": 17,
            "srh": 96,
            "cin": -40,
            "lcl": 2089,
            "humidity": 37,
            "temperature": 33,
            "lapse": 7.8,
            "srh_0_1km": 96,
            "srh_0_3km": 180,
            "srh_efficiency": 0.5,
            "shear_0_500m": 7.6,
            "critical_angle": 65,
            "low_level_lapse": 8.8,
            "cape_0_3km": 136,
            "lfc": 2380,
            "mlcape": 2236,
            "mllcl": 2298,
            "mlcin": -40,
            "mucape": 2700,
            "effective_bwd": 31,
            "effective_base_height": 0,
        }

        self.assertGreaterEqual(calculate_manual_storm(values)["wind"], 50)

    def test_detects_low_cape_downburst_with_dcape(self) -> None:
        values = {
            **self.values,
            "cape": 771,
            "high_shear": 19.4,
            "low_shear": 5.3,
            "dewpoint": 7,
            "srh": 50,
            "cin": -23,
            "lcl": 3713,
            "humidity": 18,
            "temperature": 36.4,
            "lapse": 8.5,
            "srh_0_1km": 50,
            "srh_0_3km": 92,
            "srh_efficiency": 0.35,
            "shear_0_500m": 6.3,
            "critical_angle": 33,
            "low_level_lapse": 9.8,
            "cape_0_3km": 35,
            "lfc": 4064,
        }

        without_dcape = calculate_manual_storm(values)
        with_dcape = calculate_manual_storm({**values, "dcape": 1712})

        self.assertLess(without_dcape["wind"], 50)
        self.assertGreaterEqual(with_dcape["wind"], 50)

    def test_detects_dry_heat_burst_profile_with_strong_dcape(self) -> None:
        values = {
            **self.values,
            "cape": 213,
            "high_shear": 23.8,
            "low_shear": 17.8,
            "dewpoint": 9.5,
            "srh": 54,
            "cin": -99,
            "lcl": 2408,
            "humidity": 33,
            "temperature": 27.4,
            "lapse": 7.8,
            "srh_0_1km": 54,
            "srh_0_3km": 132,
            "srh_efficiency": 0.37,
            "shear_0_500m": 6.5,
            "critical_angle": 76,
            "low_level_lapse": 9.5,
            "cape_0_3km": 6,
            "lfc": 3080,
            "dcape": 1601,
        }

        self.assertGreaterEqual(calculate_manual_storm(values)["wind"], 50)

    def test_detects_organized_wind_with_moderate_dcape(self) -> None:
        values = {
            **self.values,
            "cape": 462,
            "high_shear": 57.4,
            "low_shear": 44,
            "dewpoint": 13.9,
            "srh": 228,
            "cin": -22,
            "lcl": 519,
            "humidity": 76,
            "temperature": 18.2,
            "lapse": 7.2,
            "srh_0_1km": 228,
            "srh_0_3km": 445,
            "srh_efficiency": 0.75,
            "shear_0_500m": 16.2,
            "critical_angle": 71,
            "low_level_lapse": 8.7,
            "cape_0_3km": 123,
            "lfc": 710,
            "mucape": 499,
            "effective_srh": 205,
            "effective_bwd": 57.4,
            "dcape": 789,
        }

        without_dcape = calculate_manual_storm({
            key: value for key, value in values.items() if key != "dcape"
        })
        with_dcape = calculate_manual_storm(values)

        self.assertLess(without_dcape["wind"], 50)
        self.assertGreaterEqual(with_dcape["wind"], 50)

    def test_removes_coverage_and_mcs_from_manual_results(self) -> None:
        analysis = calculate_manual_storm(self.values)
        with_legacy_coverage = calculate_manual_storm({
            **self.values,
            "coverage": 0,
        })

        self.assertEqual(analysis, with_legacy_coverage)
        self.assertNotIn("mcs", analysis)

    def test_rejects_missing_or_non_finite_manual_values(self) -> None:
        missing = dict(self.values)
        del missing["cape"]
        with self.assertRaisesRegex(ValueError, "Missing manual input: cape"):
            calculate_manual_storm(missing)
        missing_profile = dict(self.values)
        del missing_profile["srh_0_1km"]
        with self.assertRaisesRegex(ValueError, "Missing manual input: srh_0_1km"):
            calculate_manual_storm(missing_profile)
        missing_composite = dict(self.values)
        del missing_composite["effective_srh"]
        with self.assertRaisesRegex(ValueError, "Missing manual input: effective_srh"):
            calculate_manual_storm(missing_composite)

        non_finite = dict(self.values, cape=float("nan"))
        with self.assertRaisesRegex(ValueError, "cape must be finite"):
            calculate_manual_storm(non_finite)

        invalid_profile = dict(self.values, critical_angle=float("inf"))
        with self.assertRaisesRegex(ValueError, "critical_angle must be finite"):
            calculate_manual_storm(invalid_profile)
        invalid_composite = dict(self.values, effective_bwd=float("nan"))
        with self.assertRaisesRegex(ValueError, "effective_bwd must be finite"):
            calculate_manual_storm(invalid_composite)
        invalid_dcape = dict(self.values, dcape=-1)
        with self.assertRaisesRegex(ValueError, "dcape must be non-negative"):
            calculate_manual_storm(invalid_dcape)

    def test_calibrates_tornado_score_by_the_final_overall_risk(self) -> None:
        profile = {
            "srh_0_1km": 300,
            "srh_0_3km": 300,
            "srh_efficiency": 1.0,
            "shear_0_500m": 15,
            "critical_angle": 90,
            "low_level_lapse": 7.5,
            "cape_0_3km": 400,
            "lfc": 500,
        }
        low_risk = analyze_storm(
            100, 35, 29, 20, 300, -150, 850, 85, 30, 7.5, **profile
        )
        high_risk = analyze_storm(
            1000, 35, 29, 20, 300, -50, 850, 85, 30, 7.5, **profile
        )

        self.assertAlmostEqual(low_risk["risk"], 0.58)
        self.assertAlmostEqual(low_risk["tornado"], 43.21)
        self.assertAlmostEqual(high_risk["risk"], 75.24)
        self.assertAlmostEqual(high_risk["tornado"], 68.0)

    def test_distinguishes_hslc_tornadoes_from_warm_season_hail_supercells(self) -> None:
        hslc = analyze_storm(
            250, 40, 25, 16, 400, -30, 600, 80, 16, 7.0,
            srh_0_1km=400,
            srh_0_3km=450,
            srh_efficiency=0.8,
            shear_0_500m=12,
            critical_angle=90,
            low_level_lapse=6.0,
            cape_0_3km=250,
            lfc=500,
        )
        warm_hail_supercell = analyze_storm(
            3500, 50, 15, 22, 100, -20, 1600, 60, 32, 8.0,
            srh_0_1km=50,
            srh_0_3km=350,
            srh_efficiency=0.1,
            shear_0_500m=2.5,
            critical_angle=35,
            low_level_lapse=4.2,
            cape_0_3km=100,
            lfc=2200,
        )
        elevated_rotation = analyze_storm(
            3500, 50, 25, 22, 350, -20, 700, 80, 30, 7.5,
            srh_0_1km=50,
            srh_0_3km=400,
            srh_efficiency=0.1,
            shear_0_500m=12,
            critical_angle=90,
            low_level_lapse=6.5,
            cape_0_3km=300,
            lfc=500,
        )

        self.assertGreaterEqual(hslc["tornado"], 50)
        self.assertLess(warm_hail_supercell["tornado"], 50)
        self.assertGreaterEqual(warm_hail_supercell["supercell"], 15)
        self.assertGreaterEqual(warm_hail_supercell["hail"], 50)
        self.assertLess(elevated_rotation["tornado"], 50)
        self.assertGreaterEqual(elevated_rotation["supercell"], 15)

    def test_cin_gate_only_dampens_tornado_score(self) -> None:
        profile = {
            "cape": 250,
            "high_shear": 40,
            "low_shear": 25,
            "dewpoint": 16,
            "srh": 400,
            "lcl": 600,
            "rh": 80,
            "temp": 16,
            "lapse": 7.0,
            "srh_0_1km": 400,
            "srh_0_3km": 450,
            "srh_efficiency": 0.8,
            "shear_0_500m": 12,
            "critical_angle": 90,
            "low_level_lapse": 6.0,
            "cape_0_3km": 250,
            "lfc": 500,
        }
        weak_cin = analyze_storm(cin=-30, **profile)
        strong_cin = analyze_storm(cin=-180, **profile)

        self.assertLess(strong_cin["tornado"], weak_cin["tornado"])
        self.assertEqual(strong_cin["supercell"], weak_cin["supercell"])
        self.assertEqual(strong_cin["hail"], weak_cin["hail"])

    def test_requires_finite_180m_winds_and_derives_near_surface_shear(self) -> None:
        sounding = {
            "wind10": 10,
            "dir10": 180,
            "wind180": 20,
            "dir180": 180,
            "wind925": 30,
            "dir925": 180,
            "wind850": 40,
            "dir850": 180,
            "wind700": 50,
            "dir700": 180,
            "wind500": 60,
            "dir500": 180,
            "height925": 750,
            "height850": 1500,
            "height700": 3000,
            "height500": 5500,
        }

        features = calculate_storm_motion_features(sounding)

        self.assertTrue(math.isfinite(features["shear_10m_180m"]))
        self.assertTrue(math.isfinite(features["shear_0_500m"]))
        self.assertAlmostEqual(features["shear_10m_180m"], 10 / 3.6)

        sounding["wind180"] = float("nan")
        with self.assertRaisesRegex(ValueError, "complete surface-to-3 km"):
            calculate_storm_motion_features(sounding)

    def test_keeps_extreme_environment_scores_out_of_the_near_100_range(self) -> None:
        analysis = analyze_storm(
            3700,
            35,
            29,
            20,
            300,
            0,
            850,
            85,
            30,
            7.5,
            srh_0_1km=300,
            srh_0_3km=300,
            srh_efficiency=1.0,
            shear_0_500m=15,
            critical_angle=90,
            low_level_lapse=7.5,
            cape_0_3km=400,
            lfc=500,
        )

        self.assertAlmostEqual(analysis["risk"], 89.22)
        self.assertLess(analysis["risk"], 95)
        self.assertLessEqual(analysis["tornado"], 80)
        self.assertLessEqual(analysis["hail"], 80)
        self.assertLessEqual(analysis["wind"], 80)

class CalculateBestDayWindowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.now = datetime(2026, 11, 13, 17, 0, tzinfo=ZoneInfo("Europe/Berlin"))
        self.hourly = {
            "time": [
                "2026-11-13T18:00",
                "2026-11-13T19:00",
                "2026-11-13T20:00",
                "2026-11-14T12:00",
            ],
            "cape": [5000, 100, 1000, 2500],
            "cin": [-50, -50, -50, -50],
            "temperature_2m": [25, 25, 25, 25],
            "dew_point_2m": [None, 18, 18, 18],
            "relative_humidity_2m": [70, 70, 70, 70],
            "surface_pressure": [1000, 1000, 1000, 1000],
            "temperature_925hPa": [15, 15, 15, 15],
            "temperature_850hPa": [20, 20, 20, 20],
            "temperature_700hPa": [10, 10, 10, 10],
            "temperature_500hPa": [-10, -10, -10, -10],
            "relative_humidity_925hPa": [80, 80, 80, 80],
            "relative_humidity_850hPa": [75, 75, 75, 75],
            "relative_humidity_700hPa": [60, 60, 60, 60],
            "relative_humidity_500hPa": [40, 40, 40, 40],
            "geopotential_height_925hPa": [600, 600, 600, 600],
            "geopotential_height_850hPa": [1500, 1500, 1500, 1500],
            "geopotential_height_700hPa": [3000, 3000, 3000, 3000],
            "geopotential_height_500hPa": [5500, 5500, 5500, 5500],
            "precipitation": [0, 0, 0, 0],
            "wind_speed_10m": [10, 10, 10, 10],
            "wind_direction_10m": [180, 180, 180, 180],
            "wind_speed_180m": [12, 12, 12, 12],
            "wind_direction_180m": [180, 180, 180, 180],
            "wind_speed_925hPa": [15, 15, 15, 15],
            "wind_direction_925hPa": [180, 180, 180, 180],
            "wind_speed_850hPa": [20, 20, 20, 20],
            "wind_direction_850hPa": [180, 180, 180, 180],
            "wind_speed_700hPa": [30, 30, 30, 30],
            "wind_direction_700hPa": [180, 180, 180, 180],
            "wind_speed_500hPa": [40, 40, 40, 40],
            "wind_direction_500hPa": [180, 180, 180, 180],
            "surface_elevation_m": 100,
        }

    def test_selects_best_valid_hour_separately_for_day_one_and_two(self) -> None:
        day_one = calculate_best_day_window(
            self.hourly,
            self.now.date(),
            self.now,
        )
        day_two = calculate_best_day_window(
            self.hourly,
            self.now.date().replace(day=14),
            self.now,
        )

        self.assertIsNotNone(day_one)
        self.assertIsNotNone(day_two)
        self.assertEqual(day_one["time"].hour, 20)
        self.assertEqual(day_one["environment"]["cape"], 1000)
        self.assertEqual(day_two["time"].hour, 12)
        self.assertEqual(day_two["environment"]["cape"], 2500)

    def test_derives_required_low_level_fields_and_skips_incomplete_profiles(self) -> None:
        hourly = dict(self.hourly)
        hourly["wind_speed_180m"] = [12, 12, float("nan"), 12]
        hourly["temperature_2m"] = [25, 25, float("nan"), 25]

        environment = calculate_environment(hourly, 1)
        best = calculate_best_day_window(hourly, self.now.date(), self.now)

        self.assertGreaterEqual(environment["cape_0_3km"], 0)
        self.assertGreater(environment["lfc"], 0)
        self.assertTrue(math.isfinite(environment["shear_0_500m"]))
        self.assertEqual(best["time"].hour, 19)
        for field in (
            "srh_0_1km",
            "srh_0_3km",
            "srh_efficiency",
            "critical_angle",
            "low_level_lapse",
            "cape_0_3km",
            "lfc",
        ):
            self.assertTrue(math.isfinite(environment[field]), field)

    def test_optimized_low_level_buoyancy_preserves_reference_values(self) -> None:
        metrics = calculate_low_level_buoyancy_metrics(self.hourly, 1)

        self.assertAlmostEqual(
            metrics["cape_0_3km"],
            54.439101833562724,
            delta=0.001,
        )
        self.assertAlmostEqual(metrics["lfc"], 763.7682978509388, places=5)

    def test_reuses_publisher_profile_metrics(self) -> None:
        hourly = dict(self.hourly)
        hourly["low_level_lapse"] = [5.67] * 4
        hourly["cape_0_3km"] = [222.2] * 4
        hourly["lfc"] = [900.4] * 4
        hourly["stp"] = [1.2] * 4
        hourly["scp"] = [3.4] * 4

        with patch(
            "calculations.calculate_low_level_buoyancy_metrics",
            side_effect=AssertionError("cached buoyancy metrics should be used"),
        ), patch(
            "calculations.calculate_low_level_lapse_rate",
            side_effect=AssertionError("cached lapse rate should be used"),
        ), patch(
            "calculations.calculate_spc_effective_parameters",
            side_effect=AssertionError("cached SPC composites should be used"),
        ):
            environment = calculate_environment(hourly, 1)

        self.assertEqual(environment["low_level_lapse"], 5.67)
        self.assertEqual(environment["cape_0_3km"], 222.2)
        self.assertEqual(environment["lfc"], 900.4)
        self.assertEqual(environment["stp"], 1.2)
        self.assertEqual(environment["scp"], 3.4)

    def test_passes_optional_hourly_dcape_to_environment(self) -> None:
        hourly = dict(self.hourly)
        hourly["dcape"] = [900, 900, 900, 900]

        environment = calculate_environment(hourly, 1)

        self.assertEqual(environment["dcape"], 900)

    def test_computes_spc_parameters_for_the_selected_daily_window(self) -> None:
        with patch(
            "calculations.calculate_spc_effective_parameters",
            return_value={"stp": 1.2, "scp": 3.4},
        ) as calculate_parameters:
            best = calculate_best_day_window(
                self.hourly,
                self.now.date(),
                self.now,
            )

        assert best is not None
        self.assertEqual(best["environment"]["stp"], 1.2)
        self.assertEqual(best["environment"]["scp"], 3.4)
        self.assertEqual(calculate_parameters.call_count, 1)

    def test_uses_finite_lfc_sentinel_when_profile_never_reaches_free_convection(self) -> None:
        hourly = dict(self.hourly)
        hourly.update({
            "temperature_2m": [20] * 4,
            "dew_point_2m": [10] * 4,
            "temperature_925hPa": [17] * 4,
            "temperature_850hPa": [14] * 4,
            "temperature_700hPa": [5] * 4,
            "temperature_500hPa": [-15] * 4,
            "relative_humidity_925hPa": [55] * 4,
            "relative_humidity_850hPa": [50] * 4,
            "relative_humidity_700hPa": [35] * 4,
            "relative_humidity_500hPa": [20] * 4,
        })

        features = calculate_low_level_buoyancy_metrics(hourly, 1)

        self.assertEqual(features["cape_0_3km"], 0.0)
        self.assertEqual(features["lfc"], 6000.0)


if __name__ == "__main__":
    unittest.main()
