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


@lib.register
class Watching(Component):
    day: date | None = public(date(2024, 1, 1))
    seen = ""
    template = "<div></div>"

    @public.watch("day").debounce(200)
    def changed(self, value, old_value, attr):
        self.seen = (value, old_value, attr)

    @public
    def save(self):
        pass

    @public
    def replace(self, url):
        self.replace_url(url)
        self.seen = self.request.tetra.current_url_full_path


def test_watcher_gets_the_type_of_the_attribute(tetra_request):
    component = Watching(tetra_request)
    tetra_request.tetra_components_used = set()
    response = component._call_public_method(
        tetra_request, "changed", [], "2024-02-02", date(2024, 1, 1), "day"
    )
    assert response.status_code == 200
    assert component.seen == (date(2024, 2, 2), date(2024, 1, 1), "day")


def test_cleared_date_can_be_rendered(tetra_request):
    component = resume(Watching(tetra_request), tetra_request, day="")
    assert component._render_data()["day"] == ""


def test_replace_url(tetra_request):
    tetra_request.tetra_components_used = set()
    tetra_request.tetra.set_url("http://testserver/a/?x=1")
    component = Watching(tetra_request)
    response = component._call_public_method(tetra_request, "replace", [], "/b/?y=2")
    callback = json.loads(response.content)["metadata"]["callbacks"][0]
    assert callback["args"] == ["/b/?y=2", True]
    assert component.seen == "/b/?y=2"


def test_overridden_methods_are_registered_once():
    class Child(Watching):
        other = public("")

        @public.watch("other")
        def changed(self, value, old_value, attr):
            pass

    class Diamond(Child, Watching):
        pass

    for cls in (Child, Diamond):
        methods = {method["name"]: method for method in cls._public_methods}
        assert len(methods) == len(cls._public_methods)
        assert methods["changed"] == {"name": "changed", "watch": ["other"]}
        assert len(set(cls._public_properties)) == len(cls._public_properties)


class LooseForm(forms.Form):
    age = forms.IntegerField(required=False)
    size = forms.TypedChoiceField(choices=[(1, "S"), (2, "L")], coerce=int, initial=1)
    data = forms.JSONField(initial=dict, required=False)


@lib.register
class LooseFormComponent(FormComponent):
    form_class = LooseForm
    template = "<div>{{ form.data }}{{ form.size }}</div>"


@pytest.mark.parametrize(
    "data, cleaned, errors",
    [
        ({}, {"age": None, "size": 1, "data": {}}, []),
        ({"age": "", "size": "2"}, {"age": None, "size": 2, "data": {}}, []),
        ({"age": "5", "data": '{"a": 1}'}, {"age": 5, "size": 1, "data": {"a": 1}}, []),
        ({"age": "abc", "data": "{"}, {"size": 1}, ["age", "data"]),
    ],
)
def test_form_validates_all_input(tetra_request, data, cleaned, errors):
    tetra_request.tetra_components_used = set()
    component = LooseFormComponent(tetra_request)
    component._render_data()
    component = resume(component, tetra_request, **data)
    component.submit()
    component.render()
    assert component._form.cleaned_data == cleaned
    assert list(component._form.errors) == errors


def test_json_field_shows_json(tetra_request):
    """The input showed "[object Object]", also after an invalid submit."""
    tetra_request.tetra_components_used = set()
    component = LooseFormComponent(tetra_request)
    component.data = {"a": [1]}
    assert component._data()["data"] == '{"a": [1]}'
    component = resume(component, tetra_request, data='{"b":  2}', age="abc")
    component.submit()
    assert component.form_errors.keys() == {"age"}
    assert component._data()["data"] == '{"b":  2}'


class PublicMixin:
    mixed: int = public(1)

    @public
    def mixed_method(self):
        return self.mixed


@lib.register
class WithMixin(PublicMixin, Component):
    template = "<div></div>"


@lib.register
class WithMixinToo(PublicMixin, Component):
    template = "<div></div>"

    def mixed_method(self):
        """Not public"""


def test_public_attributes_of_mixins(tetra_request):
    assert "mixed" in WithMixin._public_properties
    assert {"name": "mixed_method"} in WithMixin._public_methods
    assert resume(WithMixin(tetra_request), tetra_request, mixed=3).mixed_method() == 3
    assert "mixed" in WithMixinToo._public_properties
    assert {"name": "mixed_method"} not in WithMixinToo._public_methods
