"""Package source scanning contracts."""
import importlib.util
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


def load_checker():
    path = ROOT / 'tests/check_package.py'
    spec = importlib.util.spec_from_file_location('check_package', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class PackageTextScan(unittest.TestCase):
    def test_binary_python_cache_files_are_not_scanned_as_text(self):
        checker = load_checker()
        self.assertFalse(checker.scan_text(Path('scripts/__pycache__/ci-test-summary.cpython-312.pyc')))
        self.assertFalse(checker.scan_text(Path('scripts/__pycache__/module.pyo')))
        self.assertTrue(checker.scan_text(Path('scripts/ci-test-summary.py')))


if __name__ == '__main__':
    unittest.main()
