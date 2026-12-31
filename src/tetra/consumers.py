import logging

from time import monotonic
from typing import Set
from channels.auth import get_user
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser, AbstractUser
from channels.generic.websocket import AsyncJsonWebsocketConsumer
from django.contrib.sessions.backends.file import SessionStore

from tetra.exceptions import ProtocolError
from .registry import channels_group_registry, verify_subscription_token

logger = logging.getLogger(__name__)

# Seconds until the login of an open connection is checked again.
LOGIN_CHECK_INTERVAL = 60


def _shorten(value) -> str:
    """Limits the length of a client-controlled value for the log. Log it with %r."""
    return str(value)[:80]


class TetraConsumer(AsyncJsonWebsocketConsumer):
    """
    A consumer that handles WebSocket connections for Tetra.

    The data is sent as JSON to the client in the following format:

        {
          "type": "subscribe|unsubscribe|notify|component_update|component_remove",
          "channel": "channel_name",
          "component_id": "component_id",
          "event_name": "event_name",
          "data": {},
          "sender_id": "sender_id"  # optional
          "status": 200|400,
        }
    """

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.user: AbstractUser | None = None
        self.session: SessionStore | None = None
        self.component_id: str | None = None
        self.login_checked_at: float = 0
        self.subscribed_groups: Set[str] = set()
        user_model = get_user_model()
        self.user_prefix = f"{user_model._meta.app_label}.{user_model._meta.model_name}"

    async def connect(self) -> None:
        """
        Establish WebSocket connection and auto-subscribe to user, session, and broadcast groups.

        Closes connection if no session is available.
        """
        # Connect to session-specific channel
        self.session = self.scope.get("session")
        if not self.session:
            # Handle case where session is not available
            # There is no channels connection possible then.
            await self.close()
            return

        await self.accept()

        # Auto subscriptions: users, auth.user.*, session.*, broadcast

        # subscribe client to user-specific group if authenticated
        self.user = self.scope.get("user", AnonymousUser())
        self.login_checked_at = monotonic()
        if self.user.is_authenticated:
            user_group = f"{self.user_prefix}.{self.user.id}"
            await self.channel_layer.group_add(user_group, self.channel_name)
            self.subscribed_groups.add(user_group)
            logger.debug(f"Subscribed '{self.channel_name}' to '{user_group}' group.")

        # session keys theoretically could be None in an invalid session.
        if self.session.session_key:
            # subscribe client to session-specific group
            await self.channel_layer.group_add(
                f"session.{self.session.session_key}", self.channel_name
            )
            self.subscribed_groups.add(f"session.{self.session.session_key}")
            logger.debug(f"Subscribed '{self.channel_name}' to its session group.")

        # Connect to public broadcast group
        await self.channel_layer.group_add("broadcast", self.channel_name)
        self.subscribed_groups.add("broadcast")
        logger.debug(f"Subscribed '{self.channel_name}' to 'broadcast' group.")

        # Connect to users group, if logged in
        if self.user.is_authenticated:
            await self.channel_layer.group_add("users", self.channel_name)
            self.subscribed_groups.add("users")
            logger.debug(f"Subscribed '{self.channel_name}' to 'users' group.")

    async def disconnect(self, code) -> None:
        """Disconnects from all subscribed groups."""
        for group in self.subscribed_groups:
            await self.channel_layer.group_discard(group, self.channel_name)
        logger.debug(f"Discarded '{self.channel_name}' from all groups.")
        # remove all subscribed groups after disconnect
        self.subscribed_groups.clear()

    async def receive_json(self, content, **kwargs):
        """Handle incoming JSON messages.

        This method processes different types of messages based on the 'type' field
        in the received JSON content and routes them to appropriate handler methods.
        Supported message types include 'subscribe', 'unsubscribe', 'notify',
        'navigation', and 'data_request'. Unknown message types are logged as warnings.
        """
        if not isinstance(content, dict):
            logger.warning("WebSocket message is not an object: %r", _shorten(content))
            return
        message_type = content.get("type")
        if message_type == "subscribe":
            await self._handle_subscribe(content)
        elif message_type == "unsubscribe":
            await self._handle_unsubscribe(content)
        elif message_type == "ping":
            await self.send_json({"protocol": "tetra-1.0", "type": "pong"})
        elif message_type == "navigation":
            await self._handle_navigation(content)
        else:
            logger.warning(
                "Unknown message type received via websocket: %r",
                _shorten(message_type),
            )

    async def _check_login(self) -> None:
        """Closes the connection if the login it was opened with is no longer valid.

        This must be called before a message is delivered. The login is only checked
        again after LOGIN_CHECK_INTERVAL.
        """
        if (
            not self.user.is_authenticated
            or monotonic() - self.login_checked_at < LOGIN_CHECK_INTERVAL
        ):
            return
        # self.session caches its data, so load the session again.
        session = self.session.__class__(self.session.session_key)
        user = await get_user({"session": session})
        if user.pk != self.user.pk or not user.is_active:
            await self._close_and_stop()
        self.login_checked_at = monotonic()

    async def _close_and_stop(self) -> None:
        """Closes the connection from the server side, without waiting for the client.

        This raises StopConsumer, so messages that are still queued are not delivered.
        """
        await self.close()
        await self.websocket_disconnect({"code": 1000})

    async def _send_unified_message(
        self, message_type: str, payload: dict, metadata: dict | None = None
    ) -> None:
        """Send a message using the unified Tetra protocol."""
        await self._check_login()
        await self.send_json(
            {
                "protocol": "tetra-1.0",
                "type": message_type,
                "payload": payload,
                "metadata": metadata or {},
            }
        )

    async def _handle_subscribe(self, data: dict[str, str]) -> None:
        """Handles subscription requests to named groups."""
        group_name = data.get("group", "")
        if not group_name or not isinstance(group_name, str):
            await self._send_unified_message(
                "subscription.response",
                {
                    "group": group_name,
                    "status": "error",
                    "message": "Invalid group name",
                },
            )
            return

        # TODO: check if group name is valid, in a registry

        # Block manual subscription to automated groups
        if group_name in ["broadcast", "users"]:
            logger.warning(
                f"Manual subscription to automated group '{group_name}' blocked."
            )
            await self._send_unified_message(
                "subscription.response",
                {
                    "group": group_name,
                    "status": "error",
                    "message": f"Manual subscription to '{group_name}' group is not allowed.",
                },
            )
            return

        is_user_group = False
        if group_name.startswith(f"{self.user_prefix}."):
            # The group name must be exactly {user_prefix}.{user_id}
            # to be considered a user-specific group.
            parts = group_name[len(self.user_prefix) + 1 :].split(".")
            if len(parts) == 1:
                logger.warning(
                    "Manual subscription to private user group %r blocked.",
                    _shorten(group_name),
                )
                await self._send_unified_message(
                    "subscription.response",
                    {
                        "group": group_name,
                        "status": "error",
                        "message": "Manual subscription to private user group is not allowed.",
                    },
                )
                return

        if group_name.startswith("session."):
            # you cannot manually subscribe to a session group.
            # While we could check against the current valid session key, it is way
            # too dangerous, enabling XSS attacks. So deny that completely.
            # Don't log the group name, it contains a session key.
            logger.warning("Manual subscription to a session group blocked.")
            await self._send_unified_message(
                "subscription.response",
                {
                    "group": group_name,
                    "status": "error",
                    "message": "No manually joining of session groups allowed.",
                },
            )
            return

        if not channels_group_registry.is_allowed(group_name):
            logger.warning(
                "Subscription to unregistered group %r blocked.", _shorten(group_name)
            )
            await self._send_unified_message(
                "subscription.response",
                {
                    "group": group_name,
                    "status": "error",
                    "message": "Subscription group is not registered",
                },
            )
            return

        # The registry only knows which groups exist. The token proves that the server
        # rendered a component with this group for this session and user.
        if not verify_subscription_token(
            data.get("token"), self.session.session_key, self.user.pk, group_name
        ):
            logger.warning(
                "Subscription to group %r with an invalid token blocked.",
                _shorten(group_name),
            )
            await self._send_unified_message(
                "subscription.response",
                {
                    "group": group_name,
                    "status": "error",
                    "message": "Invalid subscription token, reload the page",
                },
            )
            return

        # check if we already subscribed to this group - if so, send "resubscribed"
        if group_name in self.subscribed_groups:
            await self._send_unified_message(
                "subscription.response",
                {
                    "group": group_name,
                    "status": "resubscribed",
                },
            )
            return

        # Join channel group
        await self.channel_layer.group_add(group_name, self.channel_name)
        self.subscribed_groups.add(group_name)
        await self._send_unified_message(
            "subscription.response",
            {
                "group": group_name,
                "status": "subscribed",
            },
        )

    async def _handle_unsubscribe(self, data: dict[str, str]) -> None:
        group_name = data.get("group")

        if isinstance(group_name, str) and group_name in self.subscribed_groups:
            await self.channel_layer.group_discard(group_name, self.channel_name)
            self.subscribed_groups.remove(group_name)
            await self._send_unified_message(
                "subscription.response",
                {
                    "group": group_name,
                    "status": "unsubscribed",
                },
            )

    async def _handle_navigation(self, data: dict) -> None:
        """Handle client-side navigation notification.

        This notifies the server that the browser URL has changed via client-side
        routing. The server can react to this if needed (e.g., updating session state,
        logging navigation events, etc.).

        Currently this is mainly informational - the T-Current-URL header sent with
        each component method call already keeps the server in sync. However, this
        allows the server to be aware of navigation events in real-time.
        """
        payload = data.get("payload")
        path = payload.get("path") if isinstance(payload, dict) else None

        if not path:
            logger.warning("Navigation event received without path")
            return

        # Log navigation for debugging
        logger.debug("Client-side navigation (ws) to %r", _shorten(path))

        # Future: Could trigger server-side route handlers here
        # For now, just acknowledge receipt (optional - fire-and-forget is fine)

        # No response needed - this is a notification, not a request

    async def subscription_response(self, event) -> None:
        """Handle confirmation of subscription from channel layer"""
        # The event should already be in tetra-1.0 protocol format
        if event.get("protocol") == "tetra-1.0":
            await self._check_login()
            await self.send_json(event)
        else:
            # Fallback: wrap in protocol format if needed for backwards compatibility
            await self._send_unified_message(
                "subscription.response",
                {
                    "group": event["group"],
                    "status": event["status"],
                    "message": event.get("message", ""),
                },
            )

    async def session_closed(self, event) -> None:
        """Close the connection, because its session was logged out."""
        await self._close_and_stop()

    async def component_data_changed(self, event) -> None:
        """Handle component data update

        This method is automatically called when a message is sent via group_send
        with the type "component.data_changed". It checks if the component has matching fields
        and if so, sends the message to the client via websocket.
        """

        # Always send the update to the client. The client-side Tetra.js will
        # find the matching components and update them.
        # Filtering on the server side is problematic because the WebSocket
        # worker might not have access to the component instances that were
        # created during the HTTP request.
        await self._send_unified_message(
            "component.data_changed",
            {
                "group": event["group"],
                "data": event["data"],
                "sender_id": event.get("sender_id"),
                "update": event.get("update", False),
            },
        )

    async def component_removed(self, event) -> None:
        """Handle component removal"""
        await self._send_unified_message(
            "component.removed",
            {
                "group": event["group"],
                "component_id": event.get("component_id"),
                "target_group": event.get("target_group"),
                "sender_id": event.get("sender_id"),
            },
        )

    async def component_created(self, event) -> None:
        """Handle component addition"""
        await self._send_unified_message(
            "component.created",
            {
                "group": event["group"],
                "data": event.get("data"),
                "component_id": event.get("component_id"),
                "target_group": event.get("target_group"),
                "sender_id": event.get("sender_id"),
            },
        )

    async def notify(self, event) -> None:
        """Handle notification"""
        type = event.pop("type")
        await self._send_unified_message(type, event)
