from asgiref.sync import async_to_sync
from django.apps import apps
from django.utils.html import escape

from .base import Component, public
from .subscription import registry
from ..dispatcher import ComponentDispatcher
from ..registry import create_subscription_token


# Global flag to track if reactive components are registered

# a registry to keep track of all reactive components instances


class ReactiveComponent(Component):
    """A component that automatically connects to a channel and receives push
    notifications."""

    __abstract__ = True
    subscription: str = ""

    def __init_subclass__(cls, **kwargs):
        """Initialize the reactive component."""
        super().__init_subclass__(**kwargs)

        # Check websocket support but don't set the global flag here
        # The flag will be set when the component is actually rendered
        from ..utils import check_websocket_support

        if not check_websocket_support():
            raise RuntimeError(
                f"{cls.__name__} is a reactive component, but WebSockets are not supported. "
            )

    def get_extra_tags(self) -> dict[str, str | None]:
        extra_tags = super().get_extra_tags()
        extra_tags["tetra-reactive"] = ""

        # Add subscribe channel group as data attribute
        subscription = self.get_subscription()
        if subscription:
            extra_tags["tetra-subscription"] = escape(subscription)
            extra_tags["tetra-subscription-token"] = self._get_subscription_token(
                subscription
            )

        return extra_tags

    def _get_subscription_token(self, subscription: str) -> str:
        """Returns the token that allows the current client to subscribe to the group."""
        # Get the user before the session key: this loads the session, which drops an
        # invalid session key.
        user_pk = self.request.user.pk
        session = self.request.session
        if not session.session_key:
            session.create()
        return create_subscription_token(session.session_key, user_pk, subscription)

    def _pre_load(self, *args, subscribe: str = "", **kwargs):
        """Handle subscription parameter before calling load().

        The subscribe parameter can be passed from the template to dynamically
        set the subscription group for this component instance.
        """
        if subscribe:
            self.subscription = subscribe
        super()._pre_load(*args, **kwargs)

    def get_subscription(self) -> str:
        """Returns the subscribed group for this component.

        This can be overridden to dynamically subscribe to channels when the
        component is created. Per default, it is evaluated once at initialization,
        not with every component cycle's load().
        """
        return self.subscription

    @public(update=False)
    def remove_component(self):
        """Removes this component in all tabs of the current session.

        Clients can call this method, so it must not reach other sessions.
        """
        async_to_sync(ComponentDispatcher.component_removed)(
            f"session.{self.request.session.session_key}", self.component_id
        )
