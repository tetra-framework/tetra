import sys
from types import ModuleType, SimpleNamespace

from tetra import component_register, state


def test_app_with_a_plain_components_module(monkeypatch):
    """Such a module has nothing to do with Tetra and stopped the server."""
    app = SimpleNamespace(name="plain_app", module=ModuleType("plain_app"))
    monkeypatch.setitem(sys.modules, "plain_app", ModuleType("plain_app"))
    monkeypatch.setitem(
        sys.modules,
        "plain_app.components",
        ModuleType("plain_app.components"),
    )
    monkeypatch.setattr(component_register.apps, "get_app_configs", lambda: [app])
    monkeypatch.setattr(state, "find_libraries_done", False)
    component_register.find_component_libraries()
