"""Behaviour that the docs promise for method calls and form components."""

import io
import json
from datetime import date, datetime, time
from decimal import Decimal

import pytest
from django import forms
from django.http import FileResponse
from django.template import RequestContext, Template

from tetra import Component, Library, public
from tetra.components.base import FormComponent
from tetra.state import encode_component
from tetra.utils import from_json, to_json

pytestmark = pytest.mark.django_db

lib = Library("documented_behaviour", "main")


def resume(component, request, **data):
    """Sends the component's public data to the client and back."""
    data = {name: getattr(component, name) for name in component._public_properties} | (
        data
    )
    state = {"encrypted": encode_component(component), "data": data}
    return type(component).from_state(from_json(to_json(state)), request)


@lib.register
class Typed(Component):
    day: date = public(date(2024, 1, 2))
    at: time | None = public(time(12, 30))
    when: datetime = public(datetime(2024, 1, 2, 3, 4))
    price: Decimal = public(Decimal("1.50"))
    day_without_hint = public(None)
    template = "<div></div>"

    def load(self, *args, **kwargs):
        self.day_without_hint = date(2024, 5, 6)


def test_public_attributes_keep_their_type(tetra_request):
    component = resume(Typed(tetra_request), tetra_request)
    assert (component.day, type(component.day)) == (date(2024, 1, 2), date)
    assert component.at == time(12, 30)
    assert component.when == datetime(2024, 1, 2, 3, 4)
    assert (component.price, type(component.price)) == (Decimal("1.50"), Decimal)
    assert component.day_without_hint == date(2024, 5, 6)


@pytest.mark.parametrize("value", ["NaN", "1e999999", "", "x", None])
def test_invalid_decimal_is_not_converted(tetra_request, value):
    component = resume(Typed(tetra_request), tetra_request, price=value)
    assert component.price == value


class TypedForm(forms.Form):
    at = forms.TimeField(initial=time(12, 30))
    day = forms.DateField(initial=date.today)
    name = forms.CharField(initial=lambda: "Jean-Luc")
    price = forms.DecimalField(initial=Decimal("1.5"))
    colors = forms.MultipleChoiceField(
        choices=[("r", "Red"), ("b", "Blue")], initial=lambda: ["r"]
    )


@lib.register
class TypedFormComponent(FormComponent):
    form_class = TypedForm
    template = "<div></div>"


def test_form_with_typed_and_callable_initial_values(tetra_request):
    component = TypedFormComponent(tetra_request)
    assert component.day == date.today()
    assert component.name == "Jean-Luc"
    assert component.colors == ["r"]
    assert "name" in component._public_properties

    component = resume(component, tetra_request, name="changed", price="2.5")
    component.submit()
    assert not component._form.errors
    assert component._form.cleaned_data == {
        "at": time(12, 30),
        "day": date.today(),
        "name": "changed",
        "price": Decimal("2.5"),
        "colors": ["r"],
    }
    component.reset()
    assert component.name == "Jean-Luc"


@lib.register
class Methods(Component):
    template = "<div>[{{ tetra.current_url_full_path }}]</div>"

    @public
    def go(self):
        pass

    @public
    def download(self, name, as_attachment):
        return FileResponse(
            io.BytesIO(b"%PDF"), filename=name, as_attachment=as_attachment
        )


@pytest.mark.parametrize("as_attachment", [True, False])
@pytest.mark.parametrize(
    "name, expected", [("a.pdf", 'attachment; filename="a.pdf"'), ("", "attachment")]
)
def test_file_response_is_downloaded(tetra_request, name, expected, as_attachment):
    component = Methods(tetra_request)
    response = component._call_public_method(
        tetra_request, "download", [], name, as_attachment
    )
    assert response.headers["Content-Disposition"] == expected


def test_url_variable_after_a_method_call(tetra_request):
    tetra_request.tetra_components_used = set()
    component = resume(Methods(tetra_request), tetra_request)
    response = component._call_public_method(tetra_request, "go", [])
    html = json.loads(response.content)["metadata"]["callbacks"][0]["args"][0]
    assert f"[{tetra_request.get_full_path()}]" in html


@pytest.mark.parametrize(
    "tag, href, text",
    [
        ('{% Link to="/a/" label=label / %}', "/a/", "A &lt; B"),
        ('{% Link to="/a/" %}Slot{% /Link %}', "/a/", "Slot"),
        ('{% Link to="/p/"|add:pk|add:"/bp/" label="x" / %}', "/p/5/bp/", "x"),
    ],
)
def test_link(tetra_request, tag, href, text):
    html = Template("{% load tetra %}" + tag).render(
        RequestContext(tetra_request, {"pk": "5", "label": "A < B"})
    )
    assert f'href="{href}"' in html
    assert text in html
