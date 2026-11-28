import pytest

import world as worldmod


@pytest.fixture(scope="session")
def world():
    return worldmod.full_world()


@pytest.fixture
def records(world):
    return worldmod.records(world)
