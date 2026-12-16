"""Client-sent component state must only update public properties.

Regression tests for a mass-assignment vulnerability: ``Component.from_state``
applied every key of the client ``state`` dict via ``setattr``, which allowed
overwriting private/non-public attributes (``_temp_files``, model ``id``, ...),
and ``TetraJSONDecoder`` accepted an arbitrary server path via ``temp_path``.
"""

import os

import pytest
from django import forms
from django.contrib.auth.models import AnonymousUser
from django.contrib.sessions.middleware import SessionMiddleware
from django.test import RequestFactory

from tetra import Library, public
from tetra.components.base import Component, FormComponent, ModelFormComponent
from tetra.state import encode_component
from tetra.utils import from_json, to_json
from apps.main.models import SimpleModel

pytestmark = pytest.mark.django_db

injection_lib = Library("state_injection", "main")


@injection_lib.register
class PrivateAttrComponent(Component):
    name = public("")
    is_admin = False

    template = "<div></div>"


@injection_lib.register
class SimpleModelEdit(ModelFormComponent):
    model = SimpleModel
    fields = ["name"]
    template = "<div>{{ form }}</div>"


class UploadForm(forms.Form):
    title = forms.CharField()
    attachment = forms.FileField(required=False)


@injection_lib.register
class UploadComponent(FormComponent):
    form_class = UploadForm
    template = "<div>{{ form }}</div>"


@pytest.fixture
def request_with_session():
    request = RequestFactory().get("/")
    request.user = AnonymousUser()
    SessionMiddleware(lambda r: None).process_request(request)
    request.session.save()
    return request


def _resume(component_cls, component, data, request):
    """Simulates the transport + ``from_state`` call done by ``views.py``."""
    state = from_json(
        to_json({"encrypted": encode_component(component), "data": data})
    )
    return component_cls.from_state(state, request)


def test_non_public_attribute_is_not_set_from_client(request_with_session):
    comp = PrivateAttrComponent(request_with_session)
    resumed = _resume(
        PrivateAttrComponent,
        comp,
        {"name": "ok", "is_admin": True, "key": comp.key},
        request_with_session,
    )
    assert resumed.name == "ok"
    assert resumed.is_admin is False


def test_model_pk_cannot_be_switched_from_client(request_with_session):
    own = SimpleModel.objects.create(name="own")
    victim = SimpleModel.objects.create(name="victim")
    comp = SimpleModelEdit(request_with_session, object=own)
    resumed = _resume(
        SimpleModelEdit,
        comp,
        {"name": "pwned", "id": victim.pk, "key": comp.key},
        request_with_session,
    )
    assert resumed.object.pk == own.pk
    resumed.submit()
    victim.refresh_from_db()
    own.refresh_from_db()
    assert victim.name == "victim"
    assert own.name == "pwned"


def test_private_temp_files_cannot_be_injected(request_with_session, tmp_path):
    secret = tmp_path / "secret.env"
    secret.write_text("SECRET=1\n")
    comp = UploadComponent(request_with_session)
    resumed = _resume(
        UploadComponent,
        comp,
        {
            "title": "t",
            "key": comp.key,
            "_temp_files": {
                "attachment": {
                    "__type": "file",
                    "name": "leak.txt",
                    "size": 9,
                    "content_type": "text/plain",
                    "temp_path": str(secret),
                }
            },
        },
        request_with_session,
    )
    assert resumed._temp_files == {}
    resumed.reset()
    assert secret.exists()


def test_json_decoder_ignores_client_temp_path(tmp_path):
    secret = tmp_path / "secret.env"
    secret.write_text("SECRET=1\n")
    decoded = from_json(
        to_json(
            {
                "f": {
                    "__type": "file",
                    "name": "x.txt",
                    "size": 9,
                    "content_type": "text/plain",
                    "temp_path": str(secret),
                }
            }
        )
    )
    file = decoded["f"]
    assert file.file is None or os.path.realpath(file.file.name) != str(secret)
