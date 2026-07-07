"""The determinism story rides on one version string — keep its copies honest."""

from importlib import metadata

import droneforge


def test_version_single_source_of_truth():
    assert droneforge.__version__ == metadata.version("droneforge")
    assert droneforge.GENERATOR == f"droneforge/{droneforge.__version__}"
