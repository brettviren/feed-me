import pytest

import contrived
import world as worldmod


@pytest.fixture(scope="session")
def world():
    return worldmod.full_world()


@pytest.fixture
def records(world):
    return worldmod.records(world)


@pytest.fixture(scope="session")
def reg2(tmp_path_factory):
    """The program's registry plus the contrived generation 2 (current = 2, layout 2)."""
    return contrived.registry_2(tmp_path_factory.mktemp("contrived2"))


@pytest.fixture(scope="session")
def reg3(tmp_path_factory):
    """Generations 1, 2 and the additive contrived generation 3."""
    return contrived.registry_3(tmp_path_factory.mktemp("contrived3"))
