"""Untrusted requests to the endpoints for component calls and navigation."""

import pytest
from django.urls import reverse

from tetra import Component, Library

pytestmark = pytest.mark.django_db


def post_call(client, **message):
    """Calls a component that does not exist, this returns 404 for a valid message."""
    payload = {
        "app_name": "main",
        "library_name": "does_not_exist",
        "component_name": "DoesNotExist",
        "method": "x",
    }
    return client.post(
        reverse("tetra:component-call"),
        data={"protocol": "tetra-1.0", "payload": payload, **message},
        content_type="application/json",
    )


@pytest.mark.parametrize(
    "request_id",
    [["a"], {"a": "b"}, 1, 0, True, False, [], "a" * 65, "<b>", "a b", "abc\n", "ä"],
)
def test_invalid_request_id_is_rejected(client, request_id):
    """The request ID is sent to all subscribers of a changed model."""
    assert post_call(client, id=request_id).status_code == 400


@pytest.mark.parametrize(
    "message", [{}, {"id": None}, {"id": ""}, {"id": "4fzyo82mvyr"}, {"id": "a" * 64}]
)
def test_valid_or_missing_request_id_is_accepted(client, message):
    assert post_call(client, **message).status_code == 404


def test_navigation_does_not_log_the_session_key(client, caplog):
    session = client.session
    session.save()
    with caplog.at_level("DEBUG", logger="tetra.views"):
        response = client.post(
            reverse("tetra:navigate"),
            data={
                "protocol": "tetra-1.0",
                "type": "navigation",
                "payload": {"path": "/some/path"},
            },
            content_type="application/json",
        )
    assert response.status_code == 204
    assert "/some/path" in caplog.text
    assert session.session_key not in caplog.text


def test_unknown_app_name_is_not_kept(client):
    """The registry is a defaultdict, so each request could take memory for good."""
    before = set(Library.registry)
    payload = {"app_name": "A" * 1000, "library_name": "x", "component_name": "x"}
    assert post_call(client, payload={**payload, "method": "x"}).status_code == 404
    assert set(Library.registry) == before


endpoint_lib = Library("call_endpoint", "main")


@endpoint_lib.register
class Endpoint(Component):
    template = "<div></div>"


VALID_PAYLOAD = {
    "app_name": "main",
    "library_name": "call_endpoint",
    "component_name": "endpoint",
    "method": "_refresh",
    "encrypted_state": "x",
    "state": {},
    "children_state": [],
    "args": [],
}


@pytest.mark.parametrize(
    "payload",
    [
        [],
        "x",
        None,
        {**VALID_PAYLOAD, "app_name": ["main"]},
        {**VALID_PAYLOAD, "method": {}},
        {**VALID_PAYLOAD, "args": "x"},
        {**VALID_PAYLOAD, "args": None},
        {**VALID_PAYLOAD, "encrypted_state": None},
        {**VALID_PAYLOAD, "state": None},
        {**VALID_PAYLOAD, "state": []},
        {**VALID_PAYLOAD, "children_state": "x"},
    ],
)
def test_malformed_payload_is_a_bad_request(client, payload):
    assert post_call(client, payload=VALID_PAYLOAD).status_code == 410
    assert post_call(client, payload=payload).status_code == 400


@pytest.mark.parametrize(
    "body", [b"\xff\xfe", b'{"a": ' + b"1" * 5000 + b"}", b"[" * 100_000]
)
@pytest.mark.parametrize("url_name", ["tetra:component-call", "tetra:navigate"])
def test_undecodable_body_is_a_bad_request(client, body, url_name):
    response = client.post(
        reverse(url_name), data=body, content_type="application/json"
    )
    assert response.status_code == 400


def test_basic_component_has_no_methods(client):
    payload = {
        **VALID_PAYLOAD,
        "library_name": "default",
        "component_name": "simple_basic_component",
    }
    assert post_call(client, payload=payload).status_code == 404
