import json

import pytest
from playwright.sync_api import Page

from tetra import Library, ReactiveComponent
from tetra.registry import verify_subscription_token

ui = Library("ui", "main")


@ui.register
class ReactiveSubscriber(ReactiveComponent):
    subscription = "main.watchablemodel.1"
    template = "<div></div>"


@pytest.mark.playwright
def test_client_sends_rendered_token(page: Page, component_locator):
    """The client passes the rendered token on when it subscribes.

    The live server does not support WebSockets, so the server side is replaced here.
    """
    messages = []
    page.route_web_socket(
        "**/ws/tetra/",
        lambda ws: ws.on_message(lambda message: messages.append(json.loads(message))),
    )
    component_locator(ReactiveSubscriber)
    page.wait_for_function("Tetra.ws && Tetra.ws.readyState === WebSocket.OPEN")
    page.wait_for_timeout(200)

    subscriptions = [m for m in messages if m["type"] == "subscribe"]
    assert subscriptions
    cookies = {cookie["name"]: cookie["value"] for cookie in page.context.cookies()}
    for message in subscriptions:
        assert message["group"] == "main.watchablemodel.1"
        assert verify_subscription_token(
            message.get("token"),
            cookies["sessionid"],
            None,
            message["group"],
        )


@pytest.mark.playwright
def test_client_subscribes_again_after_reconnect(page: Page, component_locator):
    """The server forgets the subscriptions of a lost connection."""
    connections = []

    def handle(ws):
        messages = []
        connections.append((ws, messages))
        ws.on_message(lambda message: messages.append(json.loads(message)))

    page.route_web_socket("**/ws/tetra/", handle)
    component_locator(ReactiveSubscriber)
    page.wait_for_function("Tetra.ws && Tetra.ws.readyState === WebSocket.OPEN")
    page.wait_for_timeout(200)
    connections[0][0].close()
    page.wait_for_function("Tetra.ws.readyState !== WebSocket.OPEN")
    page.wait_for_function("Tetra.ws.readyState === WebSocket.OPEN", timeout=5000)
    page.wait_for_timeout(200)

    assert len(connections) == 2
    subscriptions = [
        [m["group"] for m in messages if m["type"] == "subscribe"]
        for _, messages in connections
    ]
    assert subscriptions == [["main.watchablemodel.1"]] * 2
