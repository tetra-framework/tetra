"""Components in modules with `from __future__ import annotations`."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING

import pytest

from apps.main.models import SimpleModel
from tetra import Component, Library, public
from tetra.state import encode_component
from tetra.utils import from_json, to_json

if TYPE_CHECKING:
    from somewhere import Unknown

lib = Library("string_annotations", "main")


@lib.register
class Annotated(Component):
    obj: SimpleModel | None = public(None)
    price: Decimal = public(Decimal("1"))
    date: date = public(None)
    other: Unknown = public("x")
    template = "<div></div>"


@pytest.mark.django_db
def test_string_annotations_are_resolved(tetra_request):
    obj = SimpleModel.objects.create(name="a")
    component = Annotated(tetra_request)
    component.obj = obj
    component._render_data()

    data = from_json(to_json({"obj": obj.pk, "price": "1.5", "date": date(2024, 1, 2), "other": "y"}))
    state = {"encrypted": encode_component(component), "data": data}
    component = Annotated.from_state(state, tetra_request)
    assert component.date == date(2024, 1, 2)
    assert (component.obj, component.price, component.other) == (obj, Decimal("1.5"), "y")
