import asyncio
import logging

from asgiref.sync import async_to_sync

from .dispatcher import ComponentDispatcher

logger = logging.getLogger(__name__)


def close_session_connections(sender, request, **kwargs) -> None:
    """Closes the WebSocket connections of the session that is logged out."""
    # channels.auth.logout() sends the signal without a request.
    session_key = request.session.session_key if request else None
    if not session_key:
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        try:
            async_to_sync(ComponentDispatcher.session_closed)(session_key)
        except Exception:
            # Django deletes the session after this signal, so an error of the channel
            # layer must not stop the logout.
            logger.exception("Could not close the WebSocket connections after logout.")
    else:
        loop.create_task(ComponentDispatcher.session_closed(session_key))
