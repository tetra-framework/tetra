"""Forged state tokens must not be able to import modules or call arbitrary code."""

import enum
import io
import pickle
import sys
import types

import pytest
from django.contrib.auth import get_user_model

from tetra.state import (
    StateException,
    picklers_by_prefix,
    pickle_state,
    unpickle_state,
)

calls = []


def record_call():
    calls.append(1)


class Payload:
    def __reduce__(self):
        return record_call, ()


class Color(enum.Enum):
    RED = "r"


def dump_with_persistent_id(persistent_id) -> bytes:
    marker = object()

    class ForgingPickler(pickle.Pickler):
        def persistent_id(self, obj):
            return persistent_id if obj is marker else None

    out = io.BytesIO()
    ForgingPickler(out).dump(marker)
    return out.getvalue()


@pytest.fixture(autouse=True)
def assert_nothing_called():
    calls.clear()
    yield
    assert calls == []


def test_direct_payload_is_blocked():
    with pytest.raises(StateException, match="record_call"):
        unpickle_state(pickle.dumps(Payload()))


@pytest.mark.parametrize("prefix", sorted(picklers_by_prefix))
def test_payload_in_custom_pickler_is_blocked(prefix):
    for persistent_id in (
        (prefix, Payload()),
        (prefix, pickle.dumps(Payload())),
        prefix + b":" + pickle.dumps(Payload()),
    ):
        with pytest.raises(StateException):
            unpickle_state(dump_with_persistent_id(persistent_id))


def test_block_node_does_not_import_template_loader():
    data = {
        "loader_module": __name__,
        "loader_name": "record_call",
        "template_name": "does_not_exist.html",
        "block_path_key": "x",
    }
    with pytest.raises(StateException):
        unpickle_state(dump_with_persistent_id((b"BlockNode", data)))


@pytest.mark.parametrize(
    "module, name",
    [
        ("builtins", "getattr"),
        ("builtins", "type"),
        ("types", "CodeType"),
        ("types", "FunctionType"),
        ("types", "MethodType"),
        ("django.template.engine", "import_string"),
        ("django.template.engine", "Engine"),
        ("django.forms.renderers", "import_string"),
        ("tetra.templates", "monkey_patch_template"),
        # in an allowed module, but not allowed themselves
        ("django.db.models.sql.query", "RawQuery"),
        ("django.db.models.sql.query", "Node"),
        ("django.db.models.sql.query", "sys"),
    ],
)
def test_unsafe_globals_are_blocked(module, name):
    with pytest.raises(StateException, match="Unpickling blocked"):
        unpickle_state(f"c{module}\n{name}\n.".encode())


def dump_global(module: str, name: str) -> bytes:
    """Protocol 4 pickle of a global, its name may contain dots."""

    def text(value):
        return b"\x8c" + bytes([len(value)]) + value.encode()

    return b"\x80\x04" + text(module) + text(name) + b"\x93."


@pytest.mark.parametrize(
    "module, name",
    [
        ("collections", "abc.sys.modules"),
        ("builtins", "str.format"),
        ("enum", "Enum.__class__"),
        ("tetra.state", "StateUnpickler.find_class"),
        ("django.db.models.fields", "Field.__init__.__globals__"),
    ],
)
def test_dotted_names_are_not_followed(module, name):
    with pytest.raises(StateException, match="Unpickling blocked"):
        unpickle_state(dump_global(module, name))


def test_module_getattr_is_not_called(monkeypatch):
    """A lazy module's `__getattr__` may import other modules."""
    module = types.ModuleType("lazy_module")
    module.__getattr__ = lambda name: record_call()
    monkeypatch.setitem(sys.modules, "lazy_module", module)
    with pytest.raises(StateException, match="lazy_module.anything"):
        unpickle_state(dump_global("lazy_module", "anything"))


def test_blocked_module_is_not_imported():
    sys.modules.pop("this", None)
    with pytest.raises(StateException, match="this.s"):
        unpickle_state(b"cthis\ns\n.")
    assert "this" not in sys.modules


def test_pickle_state_contains_no_nested_pickle(db):
    user = get_user_model().objects.create(username="x")
    data = pickle_state([user])
    assert data.count(b"\x80" + bytes([pickle.DEFAULT_PROTOCOL])) == 1
    assert unpickle_state(data) == [user]


@pytest.mark.parametrize(
    "field_name", ["delete", "username", "groups", "does_not_exist", "__class__"]
)
def test_field_file_only_returns_file_fields(db, field_name):
    """A forged name must not hand out bound methods or other attributes."""
    user = get_user_model().objects.create(username="x")
    data = {
        "model": get_user_model(),
        "pk": user.pk,
        "field_name": field_name,
        "name": "",
    }
    with pytest.raises(StateException, match="FileField"):
        unpickle_state(dump_with_persistent_id((b"FieldFile", data)))


def test_field_file_only_accepts_model_classes(db):
    data = {"model": Color, "pk": 1, "field_name": "file", "name": "x.txt"}
    with pytest.raises(StateException, match="FileField"):
        unpickle_state(dump_with_persistent_id((b"FieldFile", data)))
