import os
import pytest
from django.conf import settings
from django.test import RequestFactory
from tetra import Library, public
from tetra.utils import to_json, from_json, NamedTemporaryUploadedFile
from tetra.components.base import Component, FormComponent
from django import forms
from tetra.state import decode_component, encode_component

my_lib = Library("reproduce", "main")


class SimpleForm(forms.Form):
    my_file = forms.FileField()


@my_lib.register
class FileComponent(FormComponent):
    form_class = SimpleForm
    template = "<div>{{ form.my_file }}</div>"


from django.contrib.sessions.middleware import SessionMiddleware
from django.contrib.auth.models import AnonymousUser


@pytest.mark.django_db
def test_reproduce_file_leak():
    """Verify that a user cannot access another user's uploaded file by crafting a malicious state."""
    rf = RequestFactory()
    request = rf.get("/")
    request.user = AnonymousUser()

    # Add session
    middleware = SessionMiddleware(lambda r: None)
    middleware.process_request(request)
    request.session.save()

    # 1. Simulate User A uploading a file
    file_a = NamedTemporaryUploadedFile(
        name="user_a_private.txt", content_type="text/plain", size=13, charset="utf-8"
    )
    with open(file_a.file.name, "wb") as f:
        f.write(b"hello user a")
    path_a = file_a.file.name

    # 2. User B (attacker) starts their own session
    comp_b = FileComponent(request)
    # Initial state for User B
    encrypted_state_b = encode_component(comp_b)

    # 3. User B sends a malicious request claiming User A's file
    # They craft the 'data' part of the component state
    malicious_data = {
        "my_file": {
            "__type": "file",
            "name": "user_a_private.txt",
            "size": 13,
            "content_type": "text/plain",
            "temp_path": path_a,
        },
        "key": comp_b.key,
    }

    component_state = {"encrypted": encrypted_state_b, "data": malicious_data}

    # Now simulate Component.from_state which is called in views.py
    # We use to_json/from_json to simulate the transport
    transported_state = from_json(to_json(component_state))

    # This is what views.py does:
    resumed_comp = FileComponent.from_state(transported_state, request)

    # Check if the resumed component now has User A's file
    # IT SHOULD NOT!
    assert resumed_comp.my_file is None

    # Check if it renders the filename in the form
    rendered = resumed_comp.render()
    assert "user_a_private.txt" not in rendered


@pytest.mark.django_db
def test_legit_file_persistence():
    """Ensure that legitimate file uploads persist correctly across component state reloads."""
    rf = RequestFactory()
    request = rf.get("/")
    request.user = AnonymousUser()

    # Add session
    middleware = SessionMiddleware(lambda r: None)
    middleware.process_request(request)
    request.session.save()

    # 1. User uploads a file
    file_legit = NamedTemporaryUploadedFile(
        name="legit.txt", content_type="text/plain", size=5, charset="utf-8"
    )
    with open(file_legit.file.name, "wb") as f:
        f.write(b"legit")
    path_legit = file_legit.file.name

    # 2. Component is created with this file
    comp = FileComponent(request)
    comp.my_file = file_legit
    encrypted_state = encode_component(comp)

    # 3. Next request: client sends back the state
    client_data = {
        "my_file": {
            "__type": "file",
            "name": "legit.txt",
            "size": 5,
            "content_type": "text/plain",
            # temp_path is MISSING as it's not in client JSON anymore
        },
        "key": comp.key,
    }

    component_state = {"encrypted": encrypted_state, "data": client_data}

    transported_state = from_json(to_json(component_state))
    resumed_comp = FileComponent.from_state(transported_state, request)

    # IT SHOULD PERSIST THE FILE!
    assert resumed_comp.my_file is not None
    assert resumed_comp.my_file.name == "legit.txt"
    assert resumed_comp.my_file.temporary_file_path() == path_legit
    print("SUCCESS: Legit file persistence works!")


def _resume_with_echoed_file(request, **metadata):
    """Resumes a component that has a 5 bytes text file in its state.

    ``metadata`` is what the client claims about that file."""
    file = NamedTemporaryUploadedFile(
        name="legit.txt", content_type="text/plain", size=5, charset="utf-8"
    )
    file.file.write(b"legit")
    file.file.flush()
    comp = FileComponent(request)
    comp.my_file = file
    data = {"my_file": {"__type": "file", **metadata}, "key": comp.key}
    state = {"encrypted": encode_component(comp), "data": data}
    return FileComponent.from_state(from_json(to_json(state)), request)


@pytest.mark.django_db
def test_file_metadata_is_not_taken_from_client(tetra_request):
    """Validators for name, size and type must see the values of the real upload."""
    comp = _resume_with_echoed_file(
        tetra_request, name="evil.exe", size=1, content_type="image/png"
    )
    for file in (comp.my_file, comp._temp_files["my_file"]):
        assert file.name == "legit.txt"
        assert file.size == 5
        assert file.content_type == "text/plain"
        assert file.read() == b"legit"
        file.seek(0)


@pytest.mark.django_db
def test_vanished_temp_file_is_dropped(tetra_request, monkeypatch):
    """Another request may move the temp file while the state is being resumed."""
    from tetra.components import base

    def decode_and_lose_file(*args):
        component = decode_component(*args)
        os.remove(component.my_file.temporary_file_path())
        return component

    monkeypatch.setattr(base, "decode_component", decode_and_lose_file)
    comp = _resume_with_echoed_file(
        tetra_request, name="legit.txt", size=5, content_type="text/plain"
    )
    assert comp.my_file is None
    assert comp._temp_files == {}


if __name__ == "__main__":
    # This is just to allow running it directly if needed
    pass
