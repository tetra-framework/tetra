import json
import re
import logging

from django.utils.crypto import constant_time_compare, salted_hmac

logger = logging.getLogger(__name__)


class ChannelGroupRegistry:
    """
    Manages and verifies membership for channel groups through exact names and
    pattern matching.

    This class allows registration of group names or regex patterns to maintain a registry of allowed
    groups. It checks if a given group name is either explicitly registered or matches any of the
    registered patterns.
    """

    def __init__(self):
        self._exact_groups = set()
        self._patterns = []

    def register(self, group_or_pattern):
        if isinstance(group_or_pattern, str):
            self._exact_groups.add(group_or_pattern)
        elif hasattr(group_or_pattern, "match"):
            self._patterns.append(group_or_pattern)
        else:
            raise TypeError("group_or_pattern must be a string or a regex pattern")

    def unregister(self, group_name):
        if group_name in self._exact_groups:
            self._exact_groups.remove(group_name)

    def is_allowed(self, group_name):
        if group_name in self._exact_groups:
            return True
        for pattern in self._patterns:
            if pattern.match(group_name):
                return True
        return False


channels_group_registry = ChannelGroupRegistry()


def create_subscription_token(session_key: str, user_pk, group_name: str) -> str:
    """Returns a token that allows this session and user to subscribe to the group.

    `user_pk` is None for anonymous users.
    The token is deterministic, so re-rendering a component does not change its HTML.
    """
    return salted_hmac(
        "tetra.subscription",
        json.dumps([session_key, "" if user_pk is None else str(user_pk), group_name]),
        algorithm="sha256",
    ).hexdigest()


def verify_subscription_token(
    token, session_key: str | None, user_pk, group_name: str
) -> bool:
    """Checks a client-supplied token against session, user and group name."""
    # A valid token is ASCII. Other strings may not even be encodable as UTF-8.
    if not session_key or not isinstance(token, str) or not token.isascii():
        return False
    return constant_time_compare(
        token, create_subscription_token(session_key, user_pk, group_name)
    )
