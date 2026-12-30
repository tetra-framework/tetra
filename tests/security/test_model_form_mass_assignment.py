"""Client data may only reach a ModelFormComponent's object through the validated form."""

import pytest
from django import forms
from django.db import models

from tetra import Library, public
from tetra.components.base import DynamicFormMixin, FormComponent, ModelFormComponent
from tetra.state import encode_component
from tetra.utils import from_json, to_json

pytestmark = pytest.mark.django_db

mass_lib = Library("mass_assignment", "main")


class Department(models.Model):
    name = models.CharField(max_length=20)

    class Meta:
        app_label = "main"


class Employee(models.Model):
    name = models.CharField(max_length=20)
    salary = models.IntegerField(default=100)
    is_boss = models.BooleanField(default=False)
    key = models.CharField(max_length=20, default="secret")
    department = models.ForeignKey(Department, null=True, on_delete=models.CASCADE)

    class Meta:
        app_label = "main"


class EmployeeForm(forms.ModelForm):
    class Meta:
        model = Employee
        fields = ["name", "salary", "department"]


class DisabledForm(EmployeeForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["salary"].disabled = True
        self.fields["department"].disabled = True


class RemovedForm(EmployeeForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        del self.fields["salary"]
        del self.fields["department"]


class UnlistedForm(EmployeeForm):
    salary = forms.IntegerField()

    class Meta:
        model = Employee
        fields = ["name"]


@mass_lib.register
class EmployeeEdit(ModelFormComponent):
    form_class = EmployeeForm
    template = "<div></div>"


@mass_lib.register
class DisabledEdit(ModelFormComponent):
    form_class = DisabledForm
    template = "<div></div>"


@mass_lib.register
class DynamicDisabledEdit(DynamicFormMixin, ModelFormComponent):
    form_class = EmployeeForm
    template = "<div></div>"

    def get_salary_disabled(self):
        return True

    def get_department_disabled(self):
        return True


@mass_lib.register
class RemovedEdit(ModelFormComponent):
    form_class = RemovedForm
    template = "<div></div>"


@mass_lib.register
class UnlistedEdit(ModelFormComponent):
    form_class = UnlistedForm
    template = "<div></div>"


@mass_lib.register
class PublicAttrEdit(ModelFormComponent):
    form_class = EmployeeForm
    is_boss = public(False)
    template = "<div></div>"

    @public
    def promote(self):
        self.is_boss = True


@mass_lib.register
class LoadedEdit(ModelFormComponent):
    form_class = DisabledForm
    template = "<div></div>"

    def load(self, department, *args, **kwargs):
        self.salary = 500
        self.department = department


@pytest.fixture
def department():
    return Department.objects.create(name="Sales")


@pytest.fixture
def employee(department):
    return Employee.objects.create(name="Old", department=department)


def _resume(component, data, request):
    """Simulates a call from the client, with changed ``data``."""
    data = {**component._data(), **data}
    state = {"encrypted": encode_component(component), "data": data}
    return type(component).from_state(from_json(to_json(state)), request)


@pytest.mark.parametrize(
    "component_cls", [DisabledEdit, DynamicDisabledEdit, RemovedEdit]
)
def test_disabled_and_removed_fields_are_not_saved(
    component_cls, employee, tetra_request
):
    other = Department.objects.create(name="Board")
    component = component_cls(tetra_request, object=employee)
    data = {"name": "New", "salary": 999, "department": other}
    _resume(component, data, tetra_request).submit()

    employee.refresh_from_db()
    assert employee.name == "New"
    assert employee.salary == 100
    assert employee.department.name == "Sales"


def test_form_field_that_is_not_in_meta_is_not_saved(employee, tetra_request):
    component = UnlistedEdit(tetra_request, object=employee)
    _resume(component, {"name": "New", "salary": 999}, tetra_request).submit()

    employee.refresh_from_db()
    assert employee.name == "New"
    assert employee.salary == 100


def test_invalid_form_does_not_change_unlisted_attributes(employee, tetra_request):
    component = UnlistedEdit(tetra_request, object=employee)
    resumed = _resume(component, {"name": "", "salary": 999}, tetra_request)
    resumed.submit()

    assert resumed.form_errors
    assert resumed.object.salary == 100


def test_public_attributes_do_not_reach_object(employee, tetra_request):
    component = PublicAttrEdit(tetra_request, object=employee)
    data = {"is_boss": True, "key": "stolen", "department": employee.department}
    resumed = _resume(component, data, tetra_request)
    assert resumed.is_boss is True
    assert resumed.object.is_boss is False
    assert resumed.object.key == "secret"
    resumed.submit()

    employee.refresh_from_db()
    assert employee.is_boss is False
    assert employee.key == "secret"


def test_server_side_assignments_reach_object(employee, tetra_request):
    component = PublicAttrEdit(tetra_request, object=employee)
    data = {"department": employee.department}
    resumed = _resume(component, data, tetra_request)
    resumed.promote()
    resumed.submit()

    employee.refresh_from_db()
    assert employee.is_boss is True


@pytest.mark.parametrize("as_pk", [False, True])
def test_disabled_fields_keep_values_from_load(as_pk, department, tetra_request):
    value = department.pk if as_pk else department
    component = LoadedEdit(tetra_request, department=value)
    data = {"name": "New", "salary": 999, "department": None}
    _resume(component, data, tetra_request).submit()

    created = Employee.objects.get()
    assert created.name == "New"
    assert created.salary == 500
    assert created.department == department


def test_create_and_update(department, tetra_request):
    data = {"name": "New", "salary": 1, "department": department}
    _resume(EmployeeEdit(tetra_request), data, tetra_request).submit()
    created = Employee.objects.get()
    assert (created.name, created.salary) == ("New", 1)
    assert created.department == department

    component = EmployeeEdit(tetra_request, object=created)
    data["salary"] = 2
    _resume(component, data, tetra_request).submit()
    created.refresh_from_db()
    assert created.salary == 2
    assert created.department == department


class PlainForm(forms.Form):
    name = forms.CharField()
    price = forms.IntegerField(initial=10, disabled=True)


@mass_lib.register
class PlainEdit(FormComponent):
    form_class = PlainForm
    template = "<div></div>"

    def form_valid(self, form):
        self.saved = form.cleaned_data


def test_plain_form_honours_disabled_fields(tetra_request):
    data = {"name": "New", "price": 1}
    resumed = _resume(PlainEdit(tetra_request), data, tetra_request)
    resumed.submit()
    assert resumed.saved == {"name": "New", "price": 10}
