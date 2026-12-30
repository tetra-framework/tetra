"""Untrusted requests to the endpoints for component calls and navigation."""

import pytest
from django.urls import reverse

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
