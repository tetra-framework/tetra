"""
Test that a client can only subscribe to groups that the server rendered into a component
for this client.
"""

import pytest
from apps.main.models import WatchableModel
from bs4 import BeautifulSoup
from channels.auth import AuthMiddlewareStack
from channels.testing import WebsocketCommunicator
from django.contrib.auth import get_user_model

from tetra import Library, ReactiveComponent
from tetra.consumers import TetraConsumer
from tetra.dispatcher import ComponentDispatcher
from tetra.registry import (
    channels_group_registry,
    create_subscription_token,
    verify_subscription_token,
)

ui = Library("ui", "main")


@ui.register
class SubscribedComponent(ReactiveComponent):
    subscription = "main.watchablemodel.1"
    template = "<div></div>"


@ui.register
class QuotedSubscriptionComponent(ReactiveComponent):
    subscription = '"><script>alert(1)</script>'
    template = "<div></div>"


async def assert_rejected(communicator, group, **message):
    """Asserts that subscribing fails, and that no group message reaches the client."""
    await communicator.send_json_to({"type": "subscribe", "group": group, **message})
    response = await communicator.receive_json_from()
    assert response["type"] == "subscription.response"
    assert response["payload"] == {
        "group": group,
        "status": "error",
        "message": "Invalid subscription token, reload the page",
    }
    await ComponentDispatcher.data_changed(group, {"name": "secret"})
    assert await communicator.receive_nothing()


@pytest.fixture
def group(db):
    return WatchableModel.objects.create(name="Record").get_tetra_instance_channel()


async def test_missing_token_is_rejected(tetra_ws_communicator, group):
    await assert_rejected(tetra_ws_communicator, group)


@pytest.mark.parametrize(
    "token", [None, "", "garbage", "gärbage", "\ud800", 1, True, ["a"], {"a": "b"}]
)
async def test_garbage_token_is_rejected(tetra_ws_communicator, group, token):
    await assert_rejected(tetra_ws_communicator, group, token=token)


async def test_token_for_other_group_is_rejected(tetra_ws_communicator, group):
    scope = tetra_ws_communicator.scope
    token = create_subscription_token(
        scope["session"].session_key, scope["user"].pk, "main.watchablemodel"
    )
    await assert_rejected(tetra_ws_communicator, group, token=token)


async def test_token_of_other_session_is_rejected(tetra_ws_communicator, group):
    user_pk = tetra_ws_communicator.scope["user"].pk
    token = create_subscription_token("other-session", user_pk, group)
    await assert_rejected(tetra_ws_communicator, group, token=token)


async def test_token_of_other_user_is_rejected(tetra_ws_communicator, group):
    scope = tetra_ws_communicator.scope
    session_key = scope["session"].session_key
    for user_pk in (scope["user"].pk + 1, None):
        token = create_subscription_token(session_key, user_pk, group)
        await assert_rejected(tetra_ws_communicator, group, token=token)


def test_token_without_session_key_is_rejected():
    """An invalid session has no key, a token for "no session" must not be usable."""
    token = create_subscription_token(None, None, "group")
    assert not verify_subscription_token(token, None, None, "group")


async def test_valid_token_is_accepted(tetra_ws_communicator, group, subscribe_message):
    await tetra_ws_communicator.send_json_to(
        subscribe_message(tetra_ws_communicator, group)
    )
    response = await tetra_ws_communicator.receive_json_from()
    assert response["payload"]["status"] == "subscribed"

    await ComponentDispatcher.data_changed(group, {"name": "changed"})
    response = await tetra_ws_communicator.receive_json_from()
    assert response["payload"]["data"] == {"name": "changed"}


async def test_resubscribing_needs_a_valid_token(
    tetra_ws_communicator, group, subscribe_message
):
    await tetra_ws_communicator.send_json_to(
        subscribe_message(tetra_ws_communicator, group)
    )
    await tetra_ws_communicator.receive_json_from()

    await tetra_ws_communicator.send_json_to({"type": "subscribe", "group": group})
    response = await tetra_ws_communicator.receive_json_from()
    assert response["payload"]["status"] == "error"


@pytest.mark.parametrize("group_name", [1, True, ["a"], {"a": "b"}])
async def test_non_string_group_is_rejected(tetra_ws_communicator, group_name):
    await tetra_ws_communicator.send_json_to({"type": "subscribe", "group": group_name})
    response = await tetra_ws_communicator.receive_json_from()
    assert response["payload"]["status"] == "error"
    assert response["payload"]["message"] == "Invalid group name"


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("visitor", ["user", "anonymous", "invalid cookie"])
async def test_rendered_token_is_accepted_by_consumer(
    client, component_render, visitor
):
    """The browser only passes on what the server rendered, together with its cookie."""
    if visitor == "user":
        client.force_login(get_user_model().objects.create(username="visitor"))
    elif visitor == "invalid cookie":
        client.cookies["sessionid"] = "expired"

    response = component_render(SubscribedComponent)
    html = response.content.decode()
    element = BeautifulSoup(html, "html.parser").find(attrs={"tetra-reactive": True})
    group = element["tetra-subscription"]
    session_key = client.cookies["sessionid"].value
    assert session_key != "expired"
    assert session_key not in html

    channels_group_registry.register(group)
    communicator = WebsocketCommunicator(
        AuthMiddlewareStack(TetraConsumer.as_asgi()),
        "/ws/tetra/",
        headers=[(b"cookie", f"sessionid={session_key}".encode())],
    )
    connected, _ = await communicator.connect()
    assert connected
    await communicator.send_json_to(
        {
            "type": "subscribe",
            "group": group,
            "token": element["tetra-subscription-token"],
        }
    )
    response = await communicator.receive_json_from()
    assert response["payload"] == {"group": group, "status": "subscribed"}
    await communicator.disconnect()


@pytest.mark.django_db
def test_rendered_token_is_stable(component_render):
    """A changing token would change the HTML with every update."""

    def render_token():
        html = component_render(SubscribedComponent).content
        element = BeautifulSoup(html, "html.parser").find(
            attrs={"tetra-reactive": True}
        )
        return element["tetra-subscription-token"]

    assert render_token() == render_token()


@pytest.mark.django_db
def test_group_name_is_escaped(component_render):
    html = component_render(QuotedSubscriptionComponent).content.decode()
    assert "<script>alert(1)" not in html
    element = BeautifulSoup(html, "html.parser").find(attrs={"tetra-reactive": True})
    assert element["tetra-subscription"] == QuotedSubscriptionComponent.subscription
