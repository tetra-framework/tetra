"""Arguments, context, and keys of components in templates."""

import json
import re

import pytest
from django import forms
from django.template import RequestContext, Template

from tetra import BasicComponent, Component, Library, public
from tetra.components.base import FormComponent
from tetra.state import encode_component
from tetra.utils import from_json, to_json

pytestmark = pytest.mark.django_db

tag_lib = Library("component_tag", "main")


def render(request, template, **context):
    source = "{% load tetra %}" + template
    return Template(source).render(RequestContext(request, context))


@tag_lib.register
class Positional(Component):
    template = "<div>{{ first }}-{{ second }}</div>"

    def load(self, first, second=None, *args, **kwargs):
        self.first, self.second = first, second


@tag_lib.register
class Inner(BasicComponent):
    title = "inner"
    template = "<div>{% if slots.default %}SLOT{% endif %}{{ title }}</div>"


@tag_lib.register
class MutableDefault(Component):
    items = public([])
    template = "<div></div>"

    def load(self, add=None, *args, **kwargs):
        if add:
            self.items.append(add)

    @public
    def add_item(self, value):
        self.items.append(value)


@tag_lib.register
class Child(Component):
    count = public(0)
    template = "<span>count={{ count }}</span>"


@tag_lib.register
class Parent(Component):
    template = """
    <div>
        {% component_tag.Child / %}{% component_tag.Child / %}
        {% component_tag.Child attrs: key="k1" / %}
    </div>
    """

    @public
    def go(self):
        pass


def test_positional_arguments(tetra_request):
    html = render(tetra_request, '{% component_tag.Positional "a" "b" / %}')
    assert "a-b" in html


def test_all_context_does_not_change_the_outer_context(tetra_request):
    html = render(
        tetra_request,
        "{% component_tag.Inner context: __all__ %}x{% /component_tag.Inner %}"
        "{% component_tag.Inner context: __all__ / %}<p>{{ title }}</p>",
        title="outer",
    )
    assert "<p>outer</p>" in html
    assert html.count("SLOT") == 1


@pytest.mark.parametrize("style", ["color: red;", " color:red ; ", "color: red"])
def test_style_attribute(tetra_request, style):
    @tag_lib.register
    class Styled(BasicComponent):
        template = "<div {% ... attrs %}></div>"

    html = render(
        tetra_request, "{% component_tag.Styled attrs: style=style / %}", style=style
    )
    assert 'style="color: red"' in html


def test_mutable_defaults_are_not_shared(tetra_request):
    """In-place changes of a list were visible to all users of the process."""
    assert MutableDefault(tetra_request, add="secret").items == ["secret"]
    component = MutableDefault(tetra_request)
    assert component.items == []

    # The client may leave out a property
    state = {"encrypted": encode_component(component), "data": {}}
    MutableDefault.from_state(state, tetra_request).add_item("evil")
    # and load() works on the default again, as its values are not saved
    component = MutableDefault(tetra_request)
    del component.__dict__["items"]
    state = {"encrypted": encode_component(component), "data": {}}
    MutableDefault.from_state(state, tetra_request).add_item("evil")
    assert MutableDefault.items == []


def test_children_keep_their_own_state(tetra_request):
    tetra_request.tetra_components_used = set()
    html = Parent(tetra_request).render()
    keys = re.findall(r'<span[^>]* key="([^"]+)"', html)
    name = Child.full_component_name()
    assert keys == [name, f"{name}-2", "k1"]

    children = [
        {
            "encrypted": encode_component(Child(tetra_request, key=key)),
            "data": {"key": key, "count": count},
        }
        for key, count in zip(keys, (1, 5, 7))
    ]
    parent = Parent.from_state(
        {"encrypted": encode_component(Parent(tetra_request)), "data": {}},
        tetra_request,
    )
    response = parent._call_public_method(tetra_request, "go", children)
    assert response.status_code == 200
    html = json.loads(response.content)["metadata"]["callbacks"][0]["args"][0]
    assert re.findall(r"count=(\d)", html) == ["1", "5", "7"]


class ResetForm(forms.Form):
    first_name = forms.CharField(initial="Jean-Luc")
    colors = forms.MultipleChoiceField(choices=[("r", "Red")])


@tag_lib.register
class ResetComponent(FormComponent):
    form_class = ResetForm
    template = "<div></div>"


def test_reset_restores_the_initial_values(tetra_request):
    state = {
        "encrypted": encode_component(ResetComponent(tetra_request)),
        "data": {"first_name": "changed", "colors": ["r"]},
    }
    component = ResetComponent.from_state(from_json(to_json(state)), tetra_request)
    component.reset()
    assert component.first_name == component._form["first_name"].value() == "Jean-Luc"
    assert component.colors == []
