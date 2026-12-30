"""
Test that removing a component only reaches the browser session that asked for it.
"""

import pytest
from asgiref.sync import sync_to_async
from channels.testing import WebsocketCommunicator
from django.contrib.auth.models import AnonymousUser
from django.contrib.sessions.backends.db import SessionStore

from tetra import Library, ReactiveComponent
from tetra.consumers import TetraConsumer
from tetra.registry import channels_group_registry

ui = Library("ui", "main")


@ui.register
class RemovableComponent(ReactiveComponent):
    subscription = "removable.items"
    template = "<div></div>"


async def connect(session, subscribe_message) -> WebsocketCommunicator:
    """Returns a client that is subscribed to the group of the component."""
    communicator = WebsocketCommunicator(TetraConsumer.as_asgi(), "/ws/tetra/")
    communicator.scope.update({"session": session, "user": AnonymousUser()})
    connected, _ = await communicator.connect()
    assert connected
    await communicator.send_json_to(
        subscribe_message(communicator, RemovableComponent.subscription)
    )
    response = await communicator.receive_json_from()
    assert response["payload"]["status"] == "subscribed"
    return communicator


@pytest.mark.django_db
async def test_remove_component_only_reaches_own_session(
    tetra_request, subscribe_message
):
    channels_group_registry.register(RemovableComponent.subscription)
    other_session = SessionStore()
    other_session.create()
    tabs = [await connect(tetra_request.session, subscribe_message) for _ in range(2)]
    other = await connect(other_session, subscribe_message)

    component = RemovableComponent(tetra_request)
    await sync_to_async(component.remove_component)()

    for tab in tabs:
        message = await tab.receive_json_from()
        assert message["type"] == "component.removed"
        assert message["payload"]["component_id"] == component.component_id
        assert await tab.receive_nothing()
        await tab.disconnect()
    assert await other.receive_nothing()
    await other.disconnect()
