"""Pytest path fixup for tests/regression_v035/.

freeze_baseline.py is intentionally a runnable script as well as a
module. To make `from freeze_baseline import ...` resolve under pytest
(which discovers via the tests/ package path), we add this directory
to sys.path here. This file is also auto-loaded by pytest before the
sibling test_baselines.py is imported.
"""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
