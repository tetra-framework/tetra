"""State tokens must become useless as soon as the session they belong to has ended."""

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.middleware import AuthenticationMiddleware
from django.contrib.sessions.middleware import SessionMiddleware
from django.test import RequestFactory

from tetra import Library
from tetra.components.base import Component
from tetra.state import StateException, decode_component, encode_component

pytestmark = pytest.mark.django_db

session_lib = Library("state_session", "main")


@session_lib.register
class SessionComponent(Component):
    template = "<div></div>"


def request_with_cookie(session_key):
    """Returns a request that passed the real session and auth middleware."""
    request = RequestFactory().get("/")
    request.COOKIES[settings.SESSION_COOKIE_NAME] = session_key
    SessionMiddleware(lambda r: None).process_request(request)
    AuthenticationMiddleware(lambda r: None).process_request(request)
    return request


@pytest.fixture
def alice():
    return get_user_model().objects.create(username="alice")


def test_token_is_valid_during_the_session(client, alice):
    client.force_login(alice)
    session_key = client.session.session_key
    token = encode_component(SessionComponent(request_with_cookie(session_key)))
    component = decode_component(token, request_with_cookie(session_key))
    assert isinstance(component, SessionComponent)


@pytest.mark.parametrize("suffix", ["", "alice"])
def test_token_of_user_is_invalid_after_logout(client, alice, suffix):
    client.force_login(alice)
    session_key = client.session.session_key
    token = encode_component(SessionComponent(request_with_cookie(session_key)))
    client.logout()

    with pytest.raises(StateException, match="Failed to decrypt"):
        decode_component(token, request_with_cookie(session_key + suffix))


def test_anonymous_token_is_invalid_after_session_ended(client):
    session = client.session
    session.save()
    session_key = session.session_key
    token = encode_component(SessionComponent(request_with_cookie(session_key)))
    session.flush()

    with pytest.raises(StateException, match="Failed to decrypt"):
        decode_component(token, request_with_cookie(session_key))
