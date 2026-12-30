"""``FormComponent._reset`` must only remove server-generated temp files.

Regression tests: the removal used the client-chosen upload name (resolved against
the CWD), mutated the dict while iterating and aborted on the first missing file.
"""

import os

import pytest
from django import forms
from django.contrib.auth.models import AnonymousUser
from django.contrib.sessions.middleware import SessionMiddleware
from django.test import RequestFactory

from tetra import Library
from tetra.components.base import FormComponent
from tetra.utils import NamedTemporaryUploadedFile

pytestmark = pytest.mark.django_db

reset_lib = Library("form_reset_files", "main")


class TwoFileForm(forms.Form):
    first = forms.FileField(required=False)
    second = forms.FileField(required=False)


@reset_lib.register
class TwoFileComponent(FormComponent):
    form_class = TwoFileForm
    template = "<div>{{ form }}</div>"


@pytest.fixture
def request_with_session():
    request = RequestFactory().get("/")
    request.user = AnonymousUser()
    SessionMiddleware(lambda r: None).process_request(request)
    request.session.save()
    return request


def _upload(name):
    file = NamedTemporaryUploadedFile(
        name=name, content_type="text/plain", size=1, charset="utf-8"
    )
    file.file.write(b"x")
    file.file.flush()
    return file


def test_reset_does_not_remove_file_named_like_upload(
    request_with_session, tmp_path, monkeypatch
):
    victim = tmp_path / "victim.txt"
    victim.write_text("precious")
    upload = _upload("victim.txt")
    temp_path = upload.temporary_file_path()
    comp = TwoFileComponent(request_with_session)
    monkeypatch.chdir(tmp_path)
    comp.first = upload
    comp._temp_files["first"] = upload

    comp._reset()

    assert victim.exists()
    assert not os.path.exists(temp_path)
    assert comp._temp_files == {}


def test_reset_removes_all_temp_files_and_survives_missing_ones(
    request_with_session,
):
    first, second = _upload("a.txt"), _upload("b.txt")
    first_path, second_path = first.temporary_file_path(), second.temporary_file_path()
    # Django may already have moved the first temp file (e.g. after a ModelForm save)
    os.remove(first_path)
    comp = TwoFileComponent(request_with_session)
    comp._temp_files["first"] = first
    comp._temp_files["second"] = second

    comp._reset()

    assert not os.path.exists(second_path)
    assert comp._temp_files == {}


def test_reset_skips_entries_without_file(request_with_session):
    broken = NamedTemporaryUploadedFile(
        name="gone.txt",
        content_type="text/plain",
        size=1,
        charset=None,
        create_file=False,
    )
    assert broken.file is None
    upload = _upload("b.txt")
    path = upload.temporary_file_path()
    comp = TwoFileComponent(request_with_session)
    comp._temp_files["first"] = broken
    comp._temp_files["second"] = upload

    comp._reset()

    assert not os.path.exists(path)
    assert comp._temp_files == {}
