import json

import pytest

from phsi import config as C, generate, warehouse


@pytest.fixture(scope="session")
def built():
    """Generate (if needed) and build the warehouse once per test session."""
    if not (C.DATA_RAW / "_ground_truth.json").exists():
        generate.generate()
    if not C.WAREHOUSE.exists():
        warehouse.build()
    return json.loads((C.DATA_RAW / "_ground_truth.json").read_text())
