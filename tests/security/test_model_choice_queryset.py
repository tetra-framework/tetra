"""A client may only choose objects that the form field offers."""

import pytest
from django import forms
from django.db import models

from tetra import Library, public
from tetra.components.base import Component, DynamicFormMixin, FormComponent
from tetra.state import encode_component
from tetra.utils import from_json, to_json

pytestmark = pytest.mark.django_db

choice_lib = Library("model_choice", "main")


class Make(models.Model):
    name = models.CharField(max_length=20)
    hidden = models.BooleanField(default=False)

    class Meta:
        app_label = "main"


class CarModel(models.Model):
    make = models.ForeignKey(Make, on_delete=models.CASCADE)
    name = models.CharField(max_length=20)

    class Meta:
        app_label = "main"


class MakeForm(forms.Form):
    make = forms.ModelChoiceField(Make.objects.filter(hidden=False))


class InitForm(forms.Form):
    """Sets the queryset when the form is created, which is common in Django."""

    make = forms.ModelChoiceField(Make.objects.none())

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["make"].queryset = Make.objects.filter(hidden=False)


class RemovedForm(MakeForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        del self.fields["make"]


class CarForm(forms.Form):
    make = forms.ModelChoiceField(Make.objects.all())
    model = forms.ModelChoiceField(CarModel.objects.all())
    prefix = forms.CharField(required=False)


@choice_lib.register
class MakeChoice(FormComponent):
    form_class = MakeForm
    template = "<div></div>"


@choice_lib.register
class InitChoice(FormComponent):
    form_class = InitForm
    template = "<div></div>"


@choice_lib.register
class RemovedChoice(FormComponent):
    form_class = RemovedForm
    template = "<div></div>"


@choice_lib.register
class CarChoice(DynamicFormMixin, FormComponent):
    form_class = CarForm
    template = "<div>{{ form.model }}</div>"

    def get_model_queryset(self):
        return CarModel.objects.filter(
            make=self.make, name__startswith=self.prefix or ""
        )

    @public.watch("make")
    def make_changed(self, value, old_value, attr):
        pass


@choice_lib.register
class PlainChoice(Component):
    make: Make = public(None)
    template = "<div></div>"


@pytest.fixture
def makes():
    return Make.objects.create(name="VW"), Make.objects.create(name="X", hidden=True)


def _resume(component, data, request):
    state = {"encrypted": encode_component(component), "data": data}
    return type(component).from_state(from_json(to_json(state)), request)


@pytest.mark.parametrize("component_cls", [MakeChoice, InitChoice])
def test_only_objects_of_the_queryset_are_accepted(component_cls, makes, tetra_request):
    visible, hidden = makes
    for pk, expected in [
        (visible.pk, visible),
        (str(visible.pk), visible),
        (hidden.pk, None),
        (12345, None),
        ("invalid", None),
        ("", None),
    ]:
        resumed = _resume(component_cls(tetra_request), {"make": pk}, tetra_request)
        assert resumed.make == expected


def test_removed_field_keeps_server_value(makes, tetra_request):
    visible, hidden = makes
    component = RemovedChoice(tetra_request)
    component.make = hidden
    resumed = _resume(component, {"make": visible.pk}, tetra_request)
    assert resumed.make == hidden


def test_dynamic_queryset_uses_new_values(makes, tetra_request):
    """The order of the client data must not matter."""
    golf = CarModel.objects.create(make=makes[0], name="Golf")
    polo = CarModel.objects.create(make=makes[0], name="Polo")
    other = CarModel.objects.create(make=makes[1], name="Other")

    def resume(model):
        data = {"model": model.pk, "make": makes[0].pk, "prefix": "G"}
        return _resume(CarChoice(tetra_request), data, tetra_request)

    assert resume(golf).model == golf
    assert resume(polo).model is None
    assert resume(other).model is None


def test_model_of_old_make_is_reset(makes, tetra_request):
    old_model = CarModel.objects.create(make=makes[0], name="Golf")
    component = CarChoice(tetra_request)
    component.make, component.model = makes[0], old_model
    data = {"make": makes[1].pk, "model": old_model.pk}
    resumed = _resume(component, data, tetra_request)
    assert resumed.make == makes[1]
    assert resumed.model is None

    tetra_request.tetra_components_used = set()
    response = resumed._call_public_method(
        tetra_request, "make_changed", [], makes[1].pk, makes[0].pk, "make"
    )
    assert response.status_code == 200


def test_model_property_without_form_accepts_any_object(makes, tetra_request):
    resumed = _resume(PlainChoice(tetra_request), {"make": makes[1].pk}, tetra_request)
    assert resumed.make == makes[1]
