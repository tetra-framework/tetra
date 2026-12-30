from unittest.mock import Mock

import pytest
from django.core.management import call_command


@pytest.fixture
def libs(monkeypatch):
    """Replaces all registered libraries by two mocks."""
    # Import it here: test_import_without_channels reloads tetra, so a class imported at
    # module level could differ from the one the command uses.
    from tetra import Library

    libs = {name: Mock(display_name=f"some_app.{name}") for name in ("one", "two")}
    monkeypatch.setattr(Library, "registry", {"some_app": libs})
    return libs


@pytest.fixture
def collected_assets(tmp_path, settings):
    """Collected assets of an app in STATIC_ROOT."""
    settings.STATIC_ROOT = str(tmp_path)
    path = tmp_path / "some_app" / "tetra"
    path.mkdir(parents=True)
    return path


def test_build_is_incremental_by_default(libs, collected_assets):
    call_command("tetrabuild")
    libs["one"].build.assert_called_once_with(force=False)
    libs["two"].build.assert_called_once_with(force=False)
    assert collected_assets.exists()


def test_force_rebuilds_all_libraries(libs, collected_assets):
    call_command("tetrabuild", "--force")
    libs["one"].build.assert_called_once_with(force=True)
    libs["two"].build.assert_called_once_with(force=True)
    assert not collected_assets.exists()


def test_force_single_library_keeps_other_assets(libs, collected_assets):
    call_command("tetrabuild", "some_app.one", "--force")
    libs["one"].build.assert_called_once_with(force=True)
    libs["two"].build.assert_not_called()
    assert collected_assets.exists()
