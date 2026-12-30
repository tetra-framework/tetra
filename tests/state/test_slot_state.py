"""Slots passed to a component must be found again when its state is resumed."""

import pytest
from django.template import engines
from django.template.loader import render_to_string

import tetra.state
from tetra import Component, Library
from tetra.state import StateException, pickle_state, unpickle_state

lib = Library("slot_state_test", "main")


@lib.register
class SlotBox(Component):
    template = "<div>{% slot default %}fallback{% endslot %}</div>"


@lib.register
class InlineParent(Component):
    template = """<div>{% for i in "ab" %}
    {% slot_state_test.SlotBox key=i %}inline{% /slot_state_test.SlotBox %}
    {% endfor %}</div>"""


@pytest.fixture
def pickled_boxes(monkeypatch):
    """Collects the pickled state of all rendered SlotBox components."""
    states = []

    def capture(obj):
        data = pickle_state(obj)
        if isinstance(obj, SlotBox):
            states.append(data)
        return data

    monkeypatch.setattr(tetra.state, "pickle_state", capture)
    return states


def slot_content(state):
    return unpickle_state(state)._slots["default"].nodelist[0].s


@pytest.mark.django_db
@pytest.mark.parametrize(
    "items, expected",
    [
        (["a", "b"], ["for", "for", "if", "with", "plain"]),
        ([], ["empty", "else", "with", "plain"]),
    ],
)
def test_slots_in_control_structures(tetra_request, pickled_boxes, items, expected):
    render_to_string("slots/stateful_slots.html", {"items": items}, tetra_request)
    assert [slot_content(state) for state in pickled_boxes] == expected


@pytest.mark.django_db
def test_slots_in_inline_component(tetra_request, pickled_boxes):
    engines["django"].from_string(
        "{% load tetra %}{% slot_state_test.InlineParent / %}"
    ).render({}, tetra_request)
    assert [slot_content(state) for state in pickled_boxes] == ["inline", "inline"]


@pytest.mark.django_db
def test_slot_from_unnamed_template(tetra_request, pickled_boxes):
    """Rendering works, resuming fails with a helpful message."""
    engines["django"].from_string(
        "{% load tetra %}{% slot_state_test.SlotBox %}x{% /slot_state_test.SlotBox %}"
    ).render({}, tetra_request)
    with pytest.raises(StateException, match="template without a name"):
        unpickle_state(pickled_boxes[0])
