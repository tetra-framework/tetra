"""Relations and multiple values in form components."""

import pytest
from django import forms
from django.db import models

from tetra import Component, Library, public
from tetra.components.base import FormComponent, ModelFormComponent
from tetra.state import encode_component
from tetra.utils import from_json, to_json

pytestmark = pytest.mark.django_db

relation_lib = Library("relations", "main")


class Skill(models.Model):
    name = models.CharField(max_length=20)

    class Meta:
        app_label = "main"


class Worker(models.Model):
    name = models.CharField(max_length=20)
    main_skill = models.ForeignKey(
        Skill, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    skills = models.ManyToManyField(Skill, blank=True)

    class Meta:
        app_label = "main"


class WorkerForm(forms.ModelForm):
    class Meta:
        model = Worker
        fields = ["name", "main_skill", "skills"]


@relation_lib.register
class WorkerEditor(ModelFormComponent):
    form_class = WorkerForm
    template = "<div>{{ form }}</div>"


class SearchForm(forms.Form):
    title = forms.CharField()
    skills = forms.ModelMultipleChoiceField(Skill.objects.all())
    colors = forms.MultipleChoiceField(choices=[("r", "Red"), ("g", "Green")])


@relation_lib.register
class Search(FormComponent):
    form_class = SearchForm
    template = "<div>{{ form }}</div>"

    def form_valid(self, form):
        self.result = form.cleaned_data


def resume(component, request, **changes):
    """Sends the data of the component back, like the client does."""
    data = component._data() | changes
    state = {"encrypted": encode_component(component), "data": data}
    return type(component).from_state(from_json(to_json(state)), request)


@pytest.fixture
def skills():
    return [Skill.objects.create(name=name) for name in ("a", "b", "c")]


@pytest.fixture
def worker(skills):
    worker = Worker.objects.create(name="Kim", main_skill=skills[0])
    worker.skills.set(skills[:2])
    return worker


def test_unchanged_relations_are_kept(tetra_request, worker, skills):
    component = resume(WorkerEditor(tetra_request, object=worker), tetra_request)
    component.submit()
    worker.refresh_from_db()
    assert worker.main_skill == skills[0]
    assert list(worker.skills.order_by("pk")) == skills[:2]


def test_changed_relations_are_saved(tetra_request, worker, skills):
    component = resume(
        WorkerEditor(tetra_request, object=worker),
        tetra_request,
        main_skill=skills[2].pk,
        skills=[str(skills[2].pk)],
    )
    component.submit()
    worker.refresh_from_db()
    assert worker.main_skill == skills[2]
    assert list(worker.skills.all()) == [skills[2]]


def test_relations_can_be_cleared(tetra_request, worker):
    component = WorkerEditor(tetra_request, object=worker)
    component = resume(component, tetra_request, main_skill=None, skills=[])
    component.submit()
    worker.refresh_from_db()
    assert worker.main_skill is None
    assert not worker.skills.exists()


def test_new_object_with_relations(tetra_request, skills):
    component = resume(
        WorkerEditor(tetra_request),
        tetra_request,
        name="New",
        main_skill=skills[1].pk,
        skills=[skills[0].pk],
    )
    component.submit()
    created = Worker.objects.get(name="New")
    assert created.main_skill == skills[1]
    assert list(created.skills.all()) == [skills[0]]
    # The form is empty again
    assert component.main_skill is None
    assert component.skills == []


def test_form_with_multiple_values(tetra_request, skills):
    component = Search(tetra_request)
    assert component.skills == component.colors == []
    component = resume(
        component, tetra_request, title="x", skills=[skills[0].pk], colors=["r", "g"]
    )
    component.submit()
    component.render()
    assert list(component.result["skills"]) == [skills[0]]
    assert component.result["colors"] == ["r", "g"]


def test_multiple_values_of_an_invalid_form_are_kept(tetra_request, skills):
    component = resume(
        Search(tetra_request), tetra_request, skills=[skills[0].pk], colors=["r"]
    )
    component.submit()
    component.render()
    assert set(component.form_errors) == {"title"}
    assert component.skills == [skills[0].pk]


def test_values_outside_the_queryset_are_rejected(tetra_request, skills):
    component = resume(
        Search(tetra_request), tetra_request, title="x", skills=[999], colors=["r"]
    )
    component.submit()
    assert set(component.form_errors) == {"skills"}


def test_component_classes_can_be_inherited(tetra_request, worker, skills):
    class Child(WorkerEditor):
        template = "<div>child</div>"

    class OnlyName(WorkerEditor):
        fields = ["name"]  # the model is the one of the inherited form_class

    class AbstractEditor(ModelFormComponent):
        __abstract__ = True
        model = Worker
        fields = ["main_skill"]

    class Concrete(AbstractEditor):
        template = "<div></div>"

    assert Child.form_class is WorkerEditor.form_class
    assert Child(tetra_request, object=worker).main_skill == skills[0]
    assert list(OnlyName.form_class.base_fields) == ["name"]
    assert list(Concrete.form_class.base_fields) == ["main_skill"]
    assert Concrete(tetra_request, object=worker).main_skill == skills[0]


@relation_lib.register
class WorkerView(Component):
    worker: Worker = public(None)
    template = "<div></div>"


def test_model_attribute_without_optional(tetra_request, worker):
    assert WorkerView(tetra_request)._render_data()["worker"] is None
    component = resume(WorkerView(tetra_request), tetra_request, worker=worker.pk)
    assert component.worker == worker


class Car(models.Model):
    model = models.CharField(max_length=20)

    class Meta:
        app_label = "main"


def test_form_field_named_model(tetra_request):
    """It shadowed the model class of the component."""

    class CarForm(ModelFormComponent):
        model = Car
        fields = ["model"]
        template = "<div></div>"

    component = CarForm(tetra_request, object=Car(model="Golf"))
    assert component.model == "Golf"
    component._reset()
    assert type(component.object) is Car
