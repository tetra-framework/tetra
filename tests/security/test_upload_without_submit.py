"""Uploading a file with any method only stores it temporarily until ``submit()``."""

import html
import json
import re

import pytest
from django import forms
from django.contrib.auth.models import AnonymousUser
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import models
from django.test import RequestFactory
from django.urls import reverse

from tetra import Library, public
from tetra.components.base import FormComponent, ModelFormComponent
from tetra.utils import to_json

pytestmark = pytest.mark.django_db

upload_lib = Library("upload_without_submit", "main")


class Attachment(models.Model):
    title = models.CharField(max_length=20)
    file = models.FileField(upload_to="attachments/")

    class Meta:
        app_label = "main"


class AttachmentForm(forms.Form):
    title = forms.CharField()
    file = forms.FileField()


@upload_lib.register
class AttachmentUpload(FormComponent):
    form_class = AttachmentForm
    submitted = []

    @public
    def action(self):
        pass

    def form_valid(self, form):
        file = form.cleaned_data["file"]
        self.submitted.append((file.name, file.read()))

    template = "<div></div>"


@upload_lib.register
class AttachmentEdit(ModelFormComponent):
    model = Attachment
    fields = ["title", "file"]

    @public
    def action(self):
        pass

    template = "<div></div>"


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    (tmp_path / "tetra_temp_upload").mkdir()
    AttachmentUpload.submitted.clear()


class Page:
    """Plays the client: keeps the component's data and sends it back with each call."""

    def __init__(self, client, component_cls, **kwargs):
        request = RequestFactory().get("/")
        request.session = client.session
        request.user = AnonymousUser()
        self.client = client
        self.component_cls = component_cls
        self.data = json.loads(to_json(component_cls(request, **kwargs)._render_data()))

    def call(self, method, file=None):
        data = dict(self.data)
        envelope = {
            "protocol": "tetra-1.0",
            "id": "1",
            "type": "call",
            "payload": {
                "app_name": "main",
                "library_name": "upload_without_submit",
                "component_name": self.component_cls._name,
                "method": method,
                "encrypted_state": data.pop("__state"),
                "state": data,
                "children_state": [],
                "args": [],
            },
        }
        url = reverse("tetra:component-call")
        if file:
            body = {"tetra_payload": json.dumps(envelope), "file": file}
            response = self.client.post(url, body)
        else:
            response = self.client.post(url, envelope, content_type="application/json")
        assert response.status_code == 200
        component_html = response.json()["metadata"]["callbacks"][-1]["args"][0]
        data = re.search(r'x-data-update="([^"]*)"', component_html)[1]
        self.data = json.loads(html.unescape(data))


def _upload(content=b"content"):
    return SimpleUploadedFile("a.txt", content, content_type="text/plain")


def test_form_is_not_processed_before_submit(client):
    page = Page(client, AttachmentUpload)
    page.data["title"] = "Title"
    page.call("action", file=_upload())
    assert AttachmentUpload.submitted == []

    page.call("action")
    page.call("submit")
    assert AttachmentUpload.submitted == [("a.txt", b"content")]


def test_model_is_not_created_before_submit(client):
    page = Page(client, AttachmentEdit)
    page.data["title"] = "Title"
    page.call("action", file=_upload())
    assert not Attachment.objects.exists()

    page.call("action")
    page.call("submit")
    attachment = Attachment.objects.get()
    assert attachment.title == "Title"
    assert attachment.file.read() == b"content"


def test_model_is_not_updated_before_submit(client):
    attachment = Attachment.objects.create(title="Old", file=_upload(b"old"))
    page = Page(client, AttachmentEdit, object=attachment)
    page.data["title"] = "New"
    page.call("action", file=_upload(b"new"))
    attachment.refresh_from_db()
    assert attachment.title == "Old"
    assert attachment.file.read() == b"old"

    page.call("action")
    page.call("submit")
    attachment.refresh_from_db()
    assert attachment.title == "New"
    assert attachment.file.read() == b"new"
