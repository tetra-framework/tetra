"""Django messages are embedded in inline ``<script>`` blocks.

``json.dumps`` does not escape ``</script>``, so a message could break out of the
script block. The JSON must be escaped, but still decode to the original text.
"""

import json
import re
from unittest.mock import Mock

import pytest
from django.contrib.messages import add_message, constants
from django.contrib.messages.middleware import MessageMiddleware
from django.contrib.sessions.middleware import SessionMiddleware
from django.http import HttpResponse
from django.test import RequestFactory

from tetra.middleware import TetraDetails, TetraMiddleware
from tetra.utils import json_for_script, render_scripts

PAYLOAD = "</script><script>alert(1)</script> & <b>"


def _assert_escaped_and_roundtrips(html: str):
    match = re.search(r"window\.__tetra_messages = (.*?);\s*(?:</script>|\n)", html)
    assert match, html
    assert "<" not in match.group(1)
    assert ">" not in match.group(1)
    assert "&" not in match.group(1)
    assert "<script>alert(1)" not in html
    decoded = json.loads(match.group(1))
    assert decoded[0]["message"] == PAYLOAD


def test_json_for_script_escapes_and_roundtrips():
    result = json_for_script({"a": PAYLOAD})
    assert "<" not in result and ">" not in result and "&" not in result
    assert json.loads(result) == {"a": PAYLOAD}


@pytest.mark.django_db
def test_middleware_fast_path_escapes_messages():
    request = RequestFactory().get("/")
    SessionMiddleware(lambda r: None).process_request(request)
    request.session.save()
    MessageMiddleware(lambda r: None).process_request(request)
    add_message(request, constants.INFO, PAYLOAD)
    response = HttpResponse("<html><body>test</body></html>", content_type="text/html")
    result = TetraMiddleware(Mock(return_value=response))(request)

    _assert_escaped_and_roundtrips(result.content.decode())


@pytest.mark.django_db
def test_render_scripts_escapes_messages():
    request = RequestFactory().get("/")
    request.tetra = TetraDetails(request)
    request.tetra_components_used = set()
    request.tetra_scripts_placeholder_include_alpine = False
    messages = [{"message": PAYLOAD, "level": 20, "tags": "info", "uid": "x"}]

    html = render_scripts(request, "csrf", messages)

    _assert_escaped_and_roundtrips(html)
