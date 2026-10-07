"""模型升级后的费用估算回归检查，不访问真实会话或账户服务。"""

import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


SPEC = importlib.util.spec_from_file_location(
    "hudctl_pricing", Path(__file__).parents[1] / "scripts" / "hudctl.py"
)
HUD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(HUD)

USAGE = {"input_tokens": 100, "cached_input_tokens": 60, "output_tokens": 20}
EXPECTED_COSTS = {
    "gpt-6.1-sol": 0.000286,
    "gpt-6-astra": 0.00146,
    "gpt-6-sol": 0.000292,
    "gpt-6-luna": 0.0000146,
}


class PricingTests(unittest.TestCase):
    def setUp(self):
        cache = patch.multiple(HUD, _PRICING_CACHE=None, _PRICING_CACHE_MTIME=None)
        cache.start()
        self.addCleanup(cache.stop)

    def test_new_models_use_their_own_cached_input_rates(self):
        with patch.object(HUD, "DEFAULT_PRICING_TABLE", {}):
            for model, expected in EXPECTED_COSTS.items():
                for reported_model in (model, f" {model.upper()} ", f"{model}-2026-10-01"):
                    with self.subTest(model=reported_model):
                        estimate = HUD.cost_for_usage(USAGE, reported_model)
                        self.assertTrue(estimate["cost_available"])
                        self.assertFalse(estimate["cost_approximate"])
                        self.assertEqual(estimate["cost_model"], model)
                        self.assertAlmostEqual(estimate["cost_usd"], expected, places=8)

    def test_missing_pricing_file_keeps_new_model_estimates_available(self):
        with tempfile.TemporaryDirectory(prefix="hud-pricing-") as directory:
            with patch.object(HUD, "PRICING_PATH", Path(directory) / "missing.json"):
                for model, expected in EXPECTED_COSTS.items():
                    with self.subTest(model=model):
                        estimate = HUD.cost_for_usage(USAGE, model)
                        self.assertTrue(estimate["cost_available"])
                        self.assertAlmostEqual(estimate["cost_usd"], expected, places=8)

    def test_period_views_price_mixed_model_buckets_without_fallback(self):
        stamp = HUD.dt.datetime(2026, 10, 8, 12).astimezone()
        iso = stamp.isocalendar()
        keys = {"today": stamp.date().isoformat(), "week": f"{iso.year}-W{iso.week:02d}", "month": "2026-10"}
        models = {model: USAGE.copy() for model in EXPECTED_COSTS}
        models["gpt-5.6-sol"] = USAGE.copy()
        combined = HUD.empty_usage()
        for usage in models.values():
            HUD.merge_usage(combined, usage)
        tracked = {}
        for period, key in keys.items():
            tracked[period] = {key: combined.copy()}
            tracked[f"{period}_models"] = {key: models}

        for view in HUD.period_usage_views({"tracked": tracked}, stamp):
            self.assertTrue(view["cost_available"])
            self.assertFalse(view["cost_approximate"])
            self.assertEqual(view["cost_models"], sorted(models))
            self.assertAlmostEqual(view["cost_usd"], 0.0028826, places=8)

    def test_pricing_file_update_restores_estimate_in_running_collector(self):
        with tempfile.TemporaryDirectory(prefix="hud-pricing-") as directory:
            pricing_path = Path(directory) / "pricing.json"
            pricing_path.write_text('{"models": {}}', encoding="utf-8")
            previous_mtime = pricing_path.stat().st_mtime_ns
            with patch.multiple(HUD, PRICING_PATH=pricing_path, DEFAULT_PRICING_TABLE={}):
                self.assertFalse(HUD.cost_for_usage(USAGE, "gpt-6.1-sol")["cost_available"])
                pricing_path.write_text(
                    (HUD.PLUGIN_ROOT / "config" / "pricing.json").read_text(encoding="utf-8"),
                    encoding="utf-8",
                )
                os.utime(pricing_path, ns=(previous_mtime + 1_000_000_000,) * 2)
                estimate = HUD.cost_for_usage(USAGE, "gpt-6.1-sol")
                self.assertTrue(estimate["cost_available"])
                self.assertAlmostEqual(estimate["cost_usd"], EXPECTED_COSTS["gpt-6.1-sol"], places=8)


if __name__ == "__main__":
    unittest.main()
