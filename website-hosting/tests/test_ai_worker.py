import importlib.util
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("umn_ai_worker_test", ROOT / "scripts" / "umn_ai_worker.py")
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class AIWorkerBudgetTests(unittest.TestCase):
    def test_worker_uses_at_most_half_of_logical_cores(self):
        self.assertEqual(MODULE.worker_cpu_threads(2), 1)
        self.assertEqual(MODULE.worker_cpu_threads(4), 2)
        self.assertEqual(MODULE.worker_cpu_threads(8), 4)

    def test_worker_never_returns_zero_threads(self):
        self.assertEqual(MODULE.worker_cpu_threads(1), 1)

    def test_worker_thread_budget_is_bounded(self):
        self.assertEqual(MODULE.worker_cpu_threads(256), 32)

    def test_worker_telemetry_has_a_standard_library_fallback(self):
        original = MODULE.psutil
        try:
            MODULE.psutil = None
            self.assertGreaterEqual(MODULE._logical_cpu_count(), 1)
            self.assertGreaterEqual(MODULE._available_memory_mb(), 0)
            self.assertGreaterEqual(MODULE._cpu_percent(interval=0), 0)
        finally:
            MODULE.psutil = original


if __name__ == "__main__":
    unittest.main()
