"""Exception details of public methods must not reach the client in production."""

import json
import logging

import pytest

from tetra import Library, public
from tetra.components.base import Component

error_lib = Library("method_error", "main")


@error_lib.register
class FailingMethodComponent(Component):
    @public
    def fail(self):
        raise KeyError("secret-table")

    template = "<div></div>"


def _call_fail(request):
    request.tetra_components_used = set()
    component = FailingMethodComponent(request)
    return component._call_public_method(request, "fail", [])


@pytest.mark.django_db
def test_error_response_is_generic_without_debug(tetra_request, settings, caplog):
    settings.DEBUG = False
    with caplog.at_level(logging.ERROR):
        response = _call_fail(tetra_request)
    assert response.status_code == 500
    assert "secret-table" not in response.content.decode()
    assert json.loads(response.content)["error"] == {
        "code": "ServerError",
        "message": "The server could not process the request.",
    }
    assert "secret-table" in caplog.text


@pytest.mark.django_db
def test_error_response_has_details_with_debug(tetra_request, settings):
    settings.DEBUG = True
    response = _call_fail(tetra_request)
    error = json.loads(response.content)["error"]
    assert error == {"code": "KeyError", "message": "'secret-table'"}
