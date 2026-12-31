"""Uploaded files must not stay on the server if no component took them over."""

import json
import os
from pathlib import Path

import pytest
from django import forms
from django.conf import settings
from django.contrib.auth.models import AnonymousUser
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, RequestFactory
from django.urls import reverse

from tetra import Library, public
from tetra.components.base import FormComponent
from tetra.state import encode_component
from tetra.utils import NamedTemporaryUploadedFile

pytestmark = pytest.mark.django_db

cleanup_lib = Library("upload_cleanup", "main")
TEMP_DIR = Path(settings.MEDIA_ROOT) / "tetra_temp_upload"
MOVED_FILE = TEMP_DIR / "moved"


class AttachmentForm(forms.Form):
    attachment = forms.FileField(required=False)


@cleanup_lib.register
class CleanupComponent(FormComponent):
    form_class = AttachmentForm
    note = public(None)
    template = "<div></div>"

    @public
    def read(self):
        return self.attachment.read().decode()

    @public
    def move(self):
        os.rename(self.attachment.temporary_file_path(), MOVED_FILE)

    @public
    def remove(self):
        os.remove(self.attachment.temporary_file_path())

    @public
    def fail(self):
        raise ValueError("failed")

    @public
    def move_and_fail(self):
        self.move()
        self.fail()

    @public(update=False)
    def reopen_and_fail(self):
        """`File.open()` opens a closed file by its name, which the client has chosen."""
        self.attachment.close()
        self.attachment.open()
        self.fail()


@pytest.fixture
def client():
    return Client(raise_request_exception=False)


def upload(client, method="read", files=None, state=None, **overrides):
    if state is None:
        request = RequestFactory().get("/")
        request.session = client.session
        request.session.save()
        client.cookies[settings.SESSION_COOKIE_NAME] = request.session.session_key
        request.user = AnonymousUser()
        state = encode_component(CleanupComponent(request))
    payload = {
        "app_name": "main",
        "library_name": "upload_cleanup",
        "component_name": CleanupComponent._name,
        "method": method,
        "args": [],
        "state": {},
        "encrypted_state": state,
        "children_state": [],
        **overrides,
    }
    return client.post(
        reverse("tetra:component-call"),
        {
            "tetra_payload": json.dumps({"protocol": "tetra-1.0", "payload": payload}),
            **(files or {"attachment": SimpleUploadedFile("a.txt", b"content")}),
        },
    )


def temp_files() -> list[str]:
    return [path.name for path in TEMP_DIR.iterdir()]


def test_file_is_removed_on_csrf_failure():
    client = Client(enforce_csrf_checks=True)
    client.cookies[settings.CSRF_COOKIE_NAME] = "a" * 32
    assert upload(client).status_code == 403
    assert temp_files() == []


@pytest.mark.parametrize(
    "kwargs, status_code",
    [
        ({"method": ""}, 400),
        ({"method": "does_not_exist"}, 404),
        ({"component_name": "DoesNotExist"}, 404),
        ({"state": "invalid"}, 410),
        ({"args": None}, 400),
        ({"method": "fail"}, 500),
    ],
)
def test_file_is_removed_if_the_call_fails(client, kwargs, status_code):
    assert upload(client, **kwargs).status_code == status_code
    assert temp_files() == []


def test_file_is_removed_if_the_request_is_malformed(client, settings):
    settings.DATA_UPLOAD_MAX_NUMBER_FILES = 1
    files = {name: SimpleUploadedFile("a.txt", b"x") for name in ("a", "b")}
    assert upload(client, files=files).status_code == 400
    assert temp_files() == []


def test_only_the_file_of_a_file_property_is_kept(client):
    files = {
        "attachment": [
            SimpleUploadedFile("dropped.txt", b"dropped"),
            SimpleUploadedFile("a.txt", b"content"),
        ],
        "note": SimpleUploadedFile("note.txt", b"note"),
        "unknown": SimpleUploadedFile("unknown.txt", b"unknown"),
    }
    response = upload(client, files=files)
    assert response.status_code == 200, response.content
    assert response.json()["payload"]["result"] == "content"
    (kept,) = TEMP_DIR.iterdir()
    assert kept.read_bytes() == b"content"


@pytest.mark.parametrize(
    "method, status_code, files",
    [
        ("move", 200, ["moved"]),
        ("move_and_fail", 500, ["moved"]),
        ("remove", 200, []),
    ],
)
def test_moved_or_removed_file_is_no_error(client, method, status_code, files):
    assert upload(client, method=method).status_code == status_code
    assert temp_files() == files


def test_file_named_like_the_upload_is_not_removed(client, tmp_path, monkeypatch):
    victim = tmp_path / "a.txt"
    victim.write_text("precious")
    monkeypatch.chdir(tmp_path)
    assert upload(client, method="reopen_and_fail").status_code == 500
    assert victim.exists()
    assert temp_files() == []


@pytest.mark.parametrize("data, kept", [({}, True), ({"attachment": None}, False)])
def test_only_an_emptied_file_input_removes_the_upload(client, data, kept):
    """A child component sends nothing if it has a file that is not uploaded yet."""
    request = RequestFactory().get("/")
    request.session = client.session
    request.session.save()
    request.user = AnonymousUser()
    component = CleanupComponent(request)
    file = NamedTemporaryUploadedFile("a.txt", "text/plain", 7, None)
    component.attachment = file
    assert len(temp_files()) == 1

    state = {"encrypted": encode_component(component), "data": data}
    component = CleanupComponent.from_state(state, request)
    assert (component.attachment is not None) is kept
    assert bool(temp_files()) is kept
