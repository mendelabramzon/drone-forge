import pytest

from droneforge.compiler import compile_requirements
from droneforge.core.mission import MissionSpec
from droneforge.db import ComponentDB

GEOMAG_YAML = "projects/geomag-survey/mission.yaml"
POWERLINE_YAML = "projects/powerline-inspection/mission.yaml"
FPV_YAML = "projects/fpv-scout/mission.yaml"


@pytest.fixture(scope="session")
def db(tmp_path_factory):
    path = tmp_path_factory.mktemp("db") / "test.db"
    return ComponentDB.open_or_seed(path)


@pytest.fixture(scope="session")
def geomag_mission():
    return MissionSpec.from_yaml(GEOMAG_YAML)


@pytest.fixture(scope="session")
def geomag_reqs(geomag_mission):
    return compile_requirements(geomag_mission)


@pytest.fixture(scope="session")
def geomag_design(db, geomag_mission, geomag_reqs):
    from droneforge.search import run_search
    from droneforge.search.build import build_design

    res = run_search(db, geomag_mission, geomag_reqs)
    assert res.detail is not None
    return build_design(
        "geomag-survey", geomag_mission, geomag_reqs, res.detail, db,
        db.snapshot_hash(),
    )
