"""
Test that an open WebSocket connection ends when its login is no longer valid.
"""

from types import SimpleNamespace

import pytest
from asgiref.sync import sync_to_async
from channels.auth import AuthMiddlewareStack
from channels.layers import get_channel_layer
from channels.testing import WebsocketCommunicator
from django.contrib.auth import HASH_SESSION_KEY, SESSION_KEY, get_user_model
from django.contrib.auth.signals import user_logged_out
from django.contrib.sessions.backends.db import SessionStore
from django.contrib.sessions.models import Session

from tetra import consumers
from tetra.dispatcher import ComponentDispatcher

pytestmark = pytest.mark.django_db(transaction=True)

BACKEND = "django.contrib.auth.backends.AllowAllUsersModelBackend"


@pytest.fixture(autouse=True)
def database_sessions(settings):
    settings.SESSION_ENGINE = "django.contrib.sessions.backends.db"


@pytest.fixture
def clock(monkeypatch):
    """Replaces the clock of the consumer."""
    clock = SimpleNamespace(now=1000.0)
    monkeypatch.setattr(consumers, "monotonic", lambda: clock.now, raising=False)
    return clock


@pytest.fixture
def user(client, settings):
    """A logged-in user, with a backend that also returns inactive users."""
    settings.AUTHENTICATION_BACKENDS = [BACKEND]
    user = get_user_model().objects.create(username="user")
    client.force_login(user)
    return user


async def connect(session_key: str) -> WebsocketCommunicator:
    communicator = WebsocketCommunicator(
        AuthMiddlewareStack(consumers.TetraConsumer.as_asgi()),
        "/ws/tetra/",
        headers=[(b"cookie", f"sessionid={session_key}".encode())],
    )
    connected, _ = await communicator.connect()
    assert connected
    return communicator


async def notify():
    await ComponentDispatcher.notify("broadcast", "tetra:secret", {})


async def assert_delivered(communicator):
    await notify()
    assert (await communicator.receive_json_from())["type"] == "notify"


async def assert_closed(communicator):
    """Asserts that the next output is the close message, and nothing follows."""
    assert (await communicator.receive_output())["type"] == "websocket.close"
    await notify()
    assert await communicator.receive_nothing()
    await communicator.disconnect()


async def test_logout_closes_all_connections_of_the_session(client, user):
    session_key = client.session.session_key
    tabs = [await connect(session_key), await connect(session_key)]
    other_session = SessionStore()
    other_session.create()
    other = await connect(other_session.session_key)

    await sync_to_async(client.logout)()

    for tab in tabs:
        await assert_closed(tab)
    assert (await other.receive_json_from())["type"] == "notify"
    await other.disconnect()


async def test_logout_in_running_event_loop_closes_connection(client, user):
    communicator = await connect(client.session.session_key)
    request = SimpleNamespace(session=client.session)
    user_logged_out.send(sender=type(user), request=request, user=user)
    await assert_closed(communicator)


@pytest.mark.parametrize(
    "request_", [None, SimpleNamespace(session=SimpleNamespace(session_key=None))]
)
def test_logout_without_session_key_is_ignored(request_):
    user_logged_out.send(sender=get_user_model(), request=request_, user=None)


def test_logout_works_if_channel_layer_is_down(client, user, monkeypatch, caplog):
    async def group_send(*args):
        raise ConnectionError("Redis is down")

    monkeypatch.setattr(get_channel_layer(), "group_send", group_send)
    client.logout()
    assert not Session.objects.exists()
    assert "Redis is down" in caplog.text


def change_password(user, session):
    user.set_password("new")
    user.save()


def deactivate_user(user, session):
    user.is_active = False
    user.save()


def delete_user(user, session):
    user.delete()


def delete_session(user, session):
    session.delete()


def log_in_other_user(user, session):
    other = get_user_model().objects.create(username="other")
    session[SESSION_KEY] = str(other.pk)
    session[HASH_SESSION_KEY] = other.get_session_auth_hash()
    session.save()


@pytest.mark.parametrize(
    "revoke",
    [change_password, deactivate_user, delete_user, delete_session, log_in_other_user],
)
async def test_revoked_login_closes_connection(client, user, clock, revoke):
    communicator = await connect(client.session.session_key)
    revoke(user, client.session)
    clock.now += 60
    await notify()
    await assert_closed(communicator)


async def test_revoked_login_gets_no_raw_subscription_response(client, user, clock):
    session = client.session
    communicator = await connect(session.session_key)
    group = f"session.{session.session_key}"
    session.delete()
    clock.now += 60
    await get_channel_layer().group_send(
        group, {"type": "subscription.response", "protocol": "tetra-1.0"}
    )
    await assert_closed(communicator)


async def test_login_is_checked_once_per_interval(client, user, clock):
    communicator = await connect(client.session.session_key)
    clock.now += 60
    await assert_delivered(communicator)

    client.session.delete()
    clock.now += 59
    await assert_delivered(communicator)

    clock.now += 1
    await notify()
    await assert_closed(communicator)


async def test_anonymous_connection_is_not_checked(clock):
    session = SessionStore()
    session.create()
    communicator = await connect(session.session_key)
    session.delete()
    clock.now += 60
    await assert_delivered(communicator)
    await communicator.disconnect()
