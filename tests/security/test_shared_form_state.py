"""Uploads and form errors must not be shared between component instances.

Regression tests: both were kept in mutable class attributes, so the files and errors
of one user were visible to all other users of the same server process.
"""

import pytest
from django import forms

from tetra import Library
from tetra.components.base import FormComponent
from tetra.state import encode_component
from tetra.utils import NamedTemporaryUploadedFile

pytestmark = pytest.mark.django_db

shared_lib = Library("shared_form_state", "main")


class SharedForm(forms.Form):
    title = forms.CharField()
    file = forms.FileField()


@shared_lib.register
class SharedComponent(FormComponent):
    form_class = SharedForm
    template = "<div></div>"


def _resume(request, **data):
    state = encode_component(SharedComponent(request))
    return SharedComponent.from_state({"encrypted": state, "data": data}, request)


def test_uploads_are_not_shared(tetra_request):
    upload = NamedTemporaryUploadedFile(
        name="private.txt", content_type="text/plain", size=1, charset="utf-8"
    )
    first = _resume(tetra_request, title="first", file=upload)
    assert first._temp_files == {"file": upload}

    second = _resume(tetra_request, title="second")
    assert second._temp_files == {}
    assert "file" in second._form.errors


def test_form_errors_are_not_shared(tetra_request):
    first = _resume(tetra_request)
    first.validate()
    assert "title" in first.form_errors

    assert _resume(tetra_request).form_errors == {}
