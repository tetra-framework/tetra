import json
from typing import Literal

from channels.layers import get_channel_layer

from .utils import to_json


def _to_plain_data(data: dict | None) -> dict:
    """Converts dates, models etc. to JSON types.

    Neither the channel layer nor the WebSocket consumer can serialize anything else.
    """
    return json.loads(to_json(data))


class ComponentDispatcher:
    """
    A class to dispatch notifications, updates, data and removal requests of
    components to WebSocket connections.

    It provides convenient methods to asynchronously send data to client components.
    Beware that any of the methods are asynchronous and should be called inside an
    asynchronous context. If you use them from synchronous code, you will need to use
    `async_to_sync` from `asgiref.sync` to convert synchronous code to asynchronous:

    ```python
    from tetra.dispatcher import ComponentDispatcher

    await ComponentDispatcher.update_data(
    # or async_to_sync(ComponentDispatcher.update_data)(
        "notifications.news.headline",
        {
            "headline": "Breaking News!",
        }
    )
    ```
    """

    @staticmethod
    async def notify(group: str, event_name: str, data: dict) -> None:
        """
        Sends a JavaScript notification to all WebSocket connections in a group.

        Args:
           group: WebSocket group name to send the notification to.
           event_name: Name of the event to be sent, in the form "tetra:some-event"
           data: Dictionary containing the details of the event
        """
        channel_layer = get_channel_layer()
        await channel_layer.group_send(
            group,
            {
                "type": "notify",
                "event_name": event_name,
                "data": _to_plain_data(data),
            },
        )

    @staticmethod
    async def data_changed(
        group: str,
        data: dict | None = None,
        sender_id: str | None = None,
        update: bool = False,
    ) -> None:
        """
        Sends data updates to public properties of all components that are subscribed to
        WebSocket connections in a group.

        Args:
           group: WebSocket group name to send the update to. This can be a normal
                group name or the predefined ones:
                * `auth.user.{user_id}` # or custom user model, if applicable
                * `session.{session_key}`
                * `broadcast`
           data: Dictionary containing the data to be sent to group members.
                IMPORTANT: All keys in this dict must match the components'
                public_properties names.
           sender_id: Unique identifier of the request that triggered this update.
           update: If True, the component will be refreshed after the data is updated.
        """
        channel_layer = get_channel_layer()
        await channel_layer.group_send(
            group,
            {
                "type": "component.data_changed",
                "group": group,
                "data": _to_plain_data(data),
                "sender_id": sender_id,
                "update": update,
            },
        )

    @staticmethod
    async def component_removed(
        group: str,
        component_id: str | None = None,
        target_group: str | None = None,
        sender_id: str | None = None,
    ) -> None:
        """
        Send component removal notification to all WebSocket connections in a group.

        Args:
            group: WebSocket group name to send the removal notification to
            component_id: Unique identifier of the component to be removed
            target_group: WebSocket group name of components to be removed
            sender_id: Unique identifier of the request that triggered this update.
        """
        channel_layer = get_channel_layer()
        await channel_layer.group_send(
            group,
            {
                "type": "component.removed",
                "group": group,
                "component_id": component_id,
                "target_group": target_group,  # TODO: rename to remove_id?
                "sender_id": sender_id,
            },
        )

    @staticmethod
    async def component_created(
        group: str,
        data: dict | None = None,
        component_id: str | None = None,
        target_group: str | None = None,
        sender_id: str | None = None,
    ) -> None:
        """
        Send component addition notification to all WebSocket connections in a group.

        Args:
            group: WebSocket group name to send the addition notification to
            data: Optional data associated with the new component
            component_id: Unique identifier of the component to be added
            target_group: WebSocket group name of components to be added
            sender_id: Unique identifier of the request that triggered this update.
        """
        channel_layer = get_channel_layer()
        await channel_layer.group_send(
            group,
            {
                "type": "component.created",
                "group": group,
                "data": _to_plain_data(data),
                "component_id": component_id,
                "target_group": target_group,
                "sender_id": sender_id,
            },
        )

    @staticmethod
    async def session_closed(session_key: str) -> None:
        """
        Close all WebSocket connections of a session.

        Args:
            session_key: Key of the session that is no longer valid
        """
        channel_layer = get_channel_layer()
        await channel_layer.group_send(
            f"session.{session_key}", {"type": "session.closed"}
        )

    @staticmethod
    async def subscription_response(
        group: str,
        status: Literal["subscribed", "unsubscribed", "resubscribed", "error"],
        message: str = "",
    ) -> None:
        """
        Send subscription confirmation to a WebSocket group.

        Args:
            group: WebSocket group name
            status: "subscribed", "unsubscribed", "resubscribed", or "error"
            message: Optional additional details
        """
        assert status in ["subscribed", "unsubscribed", "resubscribed", "error"]
        channel_layer = get_channel_layer()
        await channel_layer.group_send(
            group,
            {
                "type": "subscription.response",
                "group": group,
                "status": status,  # "subscribed", "unsubscribed", "error"
                "message": message or "",
            },
        )
