import logging
import re

from django.http import (
    HttpResponseNotFound,
    HttpResponseBadRequest,
    HttpResponse,
    JsonResponse,
)
from django.views.decorators.csrf import csrf_exempt, csrf_protect
from django.views.decorators.http import require_POST

from . import Library
from .components.base import RenderDataMode, used_library_urls
from .utils import from_json, NamedTemporaryFileUploadHandler, request_id
from .exceptions import StaleComponentStateError
from .state import StateException


logger = logging.getLogger(__name__)

REQUEST_ID_PATTERN = re.compile(r"[A-Za-z0-9-]{1,64}")


@csrf_exempt
def component_method(request, *args, **kwargs):
    """Override default upload handlers, to create a "persistent" temporary file for
    file uploads that are done using Tetra methods.

    Files that no component took over are removed again. After an error, these are all
    files, as the client gets no new state that refers to them."""
    upload_handler = NamedTemporaryFileUploadHandler(request)
    request.upload_handlers = [upload_handler]
    successful = False
    try:
        response = _component_method(request, *args, **kwargs)
        successful = response.status_code < 400
        return response
    finally:
        upload_handler.remove_files(keep_accepted=successful)


@csrf_protect
def _component_method(request) -> HttpResponse:
    if not request.method == "POST":
        return HttpResponseBadRequest()

    # Extract component and method info from the JSON payload
    try:
        # check if request includes multipart/form-data files
        if request.content_type.startswith("multipart/form-data"):
            payload = from_json(request.POST["tetra_payload"])
        # if the request is application/json, we need to decode it ourselves
        elif request.content_type.startswith("application/json") and request.body:
            payload = from_json(request.body.decode())
        else:
            logger.error("Unsupported content type: %s", request.content_type)
            return HttpResponseBadRequest()

        # Extract request ID and store it in context variable. It is sent to all
        # subscribers of a changed model, so don't accept arbitrary data. A missing ID
        # is allowed, the client may also create an empty one.
        if isinstance(payload, dict) and payload.get("id") not in (None, ""):
            if not (
                isinstance(payload["id"], str)
                and REQUEST_ID_PATTERN.fullmatch(payload["id"])
            ):
                logger.error(
                    "Invalid request ID in payload: it must be a string of up to 64 "
                    "letters, digits or hyphens"
                )
                return HttpResponseBadRequest()
            request_id.set(payload["id"])

        # Validate protocol and extract payload
        if not (
            isinstance(payload, dict)
            and payload.get("protocol") == "tetra-1.0"
            and "payload" in payload
        ):
            logger.error("Invalid or missing Tetra protocol in payload")
            return HttpResponseBadRequest()

        inner_payload = payload["payload"]
        if not isinstance(inner_payload, dict):
            logger.error("Tetra payload is not an object")
            return HttpResponseBadRequest()

        # Extract component location from payload
        app_name = inner_payload.get("app_name")
        library_name = inner_payload.get("library_name")
        component_name = inner_payload.get("component_name")
        method_name = inner_payload.get("method")

        if not all(
            name and isinstance(name, str)
            for name in (app_name, library_name, component_name, method_name)
        ):
            logger.error("Missing component or method information in payload")
            return HttpResponseBadRequest()

    except (ValueError, KeyError, RecursionError) as e:
        logger.error("Invalid component call: %.200r", e)
        return HttpResponseBadRequest()

    try:
        # Don't use registry[app_name], as this defaultdict would keep unknown names
        Component = Library.registry.get(app_name, {})[library_name].components[
            component_name
        ]
    except KeyError:
        return HttpResponseNotFound()
    if not hasattr(Component, "_public_methods"):
        # A BasicComponent has neither state nor public methods
        return HttpResponseNotFound()

    # Allow special internal "_refresh" method for reactive component updates
    is_refresh = method_name == "_refresh"

    if not is_refresh and method_name not in (
        m["name"] for m in Component._public_methods
    ):
        logger.warning(
            "Tetra method was requested, but not found: %s.%r",
            component_name,
            method_name[:80],
        )
        return HttpResponseNotFound()

    if not (
        isinstance(inner_payload.get("encrypted_state"), str)
        and isinstance(inner_payload.get("state"), dict)
        and isinstance(inner_payload.get("args"), list)
        and isinstance(inner_payload.get("children_state") or [], list)
    ):
        logger.error("Missing or invalid component state in payload")
        return HttpResponseBadRequest()

    # Extract component state from payload (already parsed above)
    component_state = {
        "encrypted": inner_payload.get("encrypted_state"),
        "data": inner_payload.get("state"),
        "children": inner_payload.get("children_state"),
        "args": inner_payload.get("args"),
    }
    # Add files to the component state
    if request.content_type.startswith("multipart/form-data"):
        for key in request.FILES:
            component_state["data"][key] = request.FILES[key]

    if not hasattr(request, "tetra_components_used"):
        request.tetra_components_used = set()
    request.tetra_components_used.add(Component)

    try:
        logger.debug(f"Decoding component state for '{Component.__name__}'")
        component = Component.from_state(component_state, request)
    except StateException as e:
        # This is not a server error: tokens end with the session, or expire.
        logger.warning(
            "Failed to decode state for component '%s': %s", Component.__name__, e
        )
        return JsonResponse(
            {
                "protocol": "tetra-1.0",
                "type": "call.response",
                "success": False,
                "error": {
                    "code": "InvalidComponentState",
                    "message": "The state of this component has expired. Reload the page.",
                },
            },
            status=410,
        )
    except StaleComponentStateError as e:
        # Component state references data that no longer exists
        logger.warning(f"Stale component state detected for {component_name}: {e}")
        return JsonResponse(
            {
                "protocol": "tetra-1.0",
                "type": "call.response",
                "success": False,
                "error": {
                    "code": "StaleComponentState",
                    "message": (
                        "This component's data is no longer valid. "
                        "It may have been deleted or modified by another user."
                    ),
                },
            },
            status=410,  # 410 Gone - resource no longer available
        )

    for file in component._temp_files.values():
        file.accepted = True

    # Handle special _refresh method by just rendering the component
    if is_refresh:
        # Keep the data that the user has entered, also in the child components
        component._loaded_children_state = component_state["children"]
        html = component.render(mode=RenderDataMode.UPDATE)
        response_data = {
            "protocol": "tetra-1.0",
            "success": True,
            "payload": {"html": html},
            "metadata": {
                **used_library_urls(request),
                "messages": [],
                "callbacks": [],
            },
        }
        return JsonResponse(response_data)

    logger.debug(
        f"Calling component method {component.__class__.__name__}.{method_name}() "
        f"on component ID{component.component_id}"
    )
    return component._call_public_method(
        request, method_name, component_state["children"], *component_state["args"]
    )


@require_POST
@csrf_protect
def navigate(request) -> HttpResponse:
    """
    HTTP fallback endpoint for client-side navigation notifications.

    This is called when WebSockets are unavailable or disabled. It's a fire-and-forget
    endpoint that receives navigation events from the client but doesn't need to respond
    with any data.

    The client uses fetch() to send navigation events. CSRF protection is required to
    prevent malicious sites from sending fake navigation events.
    """
    try:
        # Parse the navigation payload
        payload = from_json(request.body.decode())

        # Validate protocol
        if not (
            isinstance(payload, dict)
            and payload.get("protocol") == "tetra-1.0"
            and payload.get("type") == "navigation"
        ):
            logger.warning("Invalid navigation payload received")
            return HttpResponseBadRequest()

        inner_payload = payload.get("payload")
        path = inner_payload.get("path") if isinstance(inner_payload, dict) else None

        if not path:
            logger.warning("Navigation event received without path")
            return HttpResponseBadRequest()

        logger.debug("Client-side navigation to %r", str(path)[:80])

        # Future: Could trigger server-side route handlers or analytics here
        # For now, just acknowledge receipt

        # Return minimal success response (204 No Content is appropriate for fire-and-forget)
        return HttpResponse(status=204)

    except (ValueError, RecursionError) as e:
        logger.error("Error parsing navigation payload: %.200r", e)
        return HttpResponseBadRequest()
