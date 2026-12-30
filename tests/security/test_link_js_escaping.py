"""``Link`` puts ``to`` / ``active_class`` into JavaScript strings of Alpine expressions.

The browser decodes HTML entities before Alpine evaluates the expression, so HTML
autoescaping alone does not stop a value like ``x'+alert(1)+'``.
"""

from html.parser import HTMLParser

import pytest
from django.contrib.auth.models import AnonymousUser
from django.contrib.sessions.middleware import SessionMiddleware
from django.test import RequestFactory

from tetra import Library
from tetra.components.default.link import Link

pytestmark = pytest.mark.django_db

PAYLOAD = "x'+alert(1)+'"


class _AttrCollector(HTMLParser):
    def __init__(self):
        super().__init__()
        self.attrs = {}

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.attrs = dict(attrs)


def _render_link(**kwargs):
    if not getattr(Link, "_library", None):
        Library("default", "tetra").register(Link)
    request = RequestFactory().get("/")
    request.user = AnonymousUser()
    SessionMiddleware(lambda r: None).process_request(request)
    request.session.save()
    collector = _AttrCollector()
    collector.feed(Link(request, **kwargs).render())
    return collector.attrs


def test_to_cannot_break_out_of_js_string():
    attrs = _render_link(to=PAYLOAD)
    # attribute values as decoded by the browser, i.e. what Alpine evaluates
    assert PAYLOAD not in attrs["@click.prevent"]
    assert PAYLOAD not in attrs[":class"]
    assert "x\\u0027+alert(1)+\\u0027" in attrs["@click.prevent"]
    # href stays a plain, HTML-escaped attribute value
    assert attrs["href"] == PAYLOAD


def test_active_class_cannot_break_out_of_js_string():
    attrs = _render_link(to="/a/", active_class=PAYLOAD)
    assert PAYLOAD not in attrs[":class"]
    assert "x\\u0027+alert(1)+\\u0027" in attrs[":class"]
