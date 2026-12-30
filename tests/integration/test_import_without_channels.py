import sys
import pytest
from unittest.mock import patch


@pytest.fixture(autouse=True)
def restore_sys_modules():
    """Put the original tetra modules back, so later tests don't see duplicate classes."""
    saved = dict(sys.modules)
    yield
    sys.modules.clear()
    sys.modules.update(saved)


def test_import_tetra_without_channels():
    """
    Test that tetra can be imported without channels,
    but 'from tetra import ReactiveComponent' fails.
    """
    # Mock 'channels' as missing. This also restores the original modules afterwards, as
    # a second copy of tetra's classes would break other tests.
    with patch.dict(sys.modules, {"channels": None}):
        # Clear tetra from sys.modules
        to_delete = [name for name in sys.modules if name.startswith("tetra")]
        for name in to_delete:
            del sys.modules[name]

        import tetra

        assert tetra.__name__ == "tetra"

        with pytest.raises(ImportError) as excinfo:
            from tetra import ReactiveComponent  # noqa

        assert "ReactiveComponent requires 'channels'" in str(excinfo.value)


def test_reactivecomponent_not_in_tetra_star_exports():
    """Verify that ReactiveComponent is excluded from star exports when channels is missing."""
    with patch.dict(sys.modules, {"channels": None}):
        # We need to clear tetra from sys.modules to force re-import under mock
        if "tetra" in sys.modules:
            del sys.modules["tetra"]
        if "tetra.components" in sys.modules:
            del sys.modules["tetra.components"]

        import tetra

        assert "ReactiveComponent" not in tetra.__all__
