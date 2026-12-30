---
title: Threat Model
---

# Threat model: Tetra
<!-- threat-model-format: 1 -->

Status: draft. Statements marked `(assumed)` are not confirmed by an owner yet.

## System
Tetra is a component framework, installed as a Python library into a Django project. It adds HTTP endpoints for calling
component methods, an optional WebSocket consumer (Django Channels), template tags, a browser runtime (Alpine.js), and
management commands that build JS/CSS with esbuild. The application owner operates it, typically on a public,
multi-user website `(assumed)`. Component state is kept in an encrypted token in the browser, not on the server.
Not shipped: `tests/`, `docs/`, `demosite/`, `scripts/`, CI configuration.

## Principals
- P1 Anonymous visitor: anyone who can open a page with a component. Controls: request body and headers of the Tetra
  endpoints, including `T-Current-URL`, uploaded files, public properties, method arguments, and WebSocket messages.
  Trusted for: nothing.
- P2 Authenticated user: like P1, plus an own session and valid state tokens for the components rendered for them.
  Trusted for: calling public methods of these components. Not trusted for data of other users.
- P3 Third-party website: a page of another origin, open in the browser of P2. Controls: cross-site requests.
  Trusted for: nothing.
- P4 Application developer: writes components, templates, settings, picklers, and group registrations. Trusted for:
  everything in the application, including the authorization inside `load()` and public methods.
- P5 Operator: holds `SECRET_KEY`, runs management commands, controls the server. Trusted for: everything.

## Assets
- A1 Server integrity: code execution or access to arbitrary server files.
- A2 Private component state: private attributes and `load()` arguments, which often carry authorization decisions.
- A3 Data of other users: model instances, uploaded files, and pushed WebSocket messages.
- A4 Browser sessions of users: script execution or forged method calls in their name.
- A5 Availability of the application for other users.

## Wanted
- W1 Code execution or import of modules through state unpickling, even with a forged token. Where: S2. Why: the safe
  list is the documented second line of defence.
- W2 A client reads, forges, or changes private component state, or uses a token of another session or user.
  Where: S1, S2. Why: the token acts as an authentication token.
- W3 A client calls a method or sets an attribute that is not declared public. Where: S1.
- W4 A client reads, moves, overwrites, or deletes a server file through upload handling. Where: S3.
- W5 A client receives WebSocket messages of a private user or session group, or of an unregistered group. Where: S4.
- W6 Data of one user runs as script in the browser of another user because Tetra omits escaping. Where: S5, S6.
- W7 A cross-site request triggers a component method. Where: S1.
- W8 One or a few unauthenticated requests exhaust server memory, disk, or CPU `(assumed)`. Where: S1, S3, S4.

## Not wanted
- N1 Forged component state (loading any model instance, any `load()` arguments, any QuerySet) that needs a leaked
  `SECRET_KEY`. Code execution or module imports stay wanted (W1).
  Reason: a secret key is a documented precondition. Source: `docs/state-security.md`.
- N2 Continued use of a component within the lifetime of its state token, after an authorization that only the view
  checked has changed. Reason: documented behaviour, the application checks again in `load()` or in the method.
  Source: `docs/state-security.md`.
- N3 Exposure of all fields of a `form_class` to the client. Reason: documented, the developer selects the fields.
  Source: `docs/form-components.md`.

## Validation
- V1 A finding names the principal, the request or message that they send, and the code path to the operation.
- V2 A finding shows that the defect is in Tetra, not only in a component that ignores the documentation `(assumed)`.
- V3 An unpickling finding names the allowed global or class and the harmful call that it makes possible.
- V4 A script injection finding names the source of the data and the output position without escaping.
- V5 Tests: `uv run pytest tests/security tests/state tests/ws`. Forged tokens are built as in
  `tests/security/test_state_unpickling.py`.

## Surfaces
### S1 Component method endpoint
- paths: `src/tetra/views.py`, `src/tetra/urls.py`, `src/tetra/components/base.py`, `src/tetra/components/callbacks.py`, `src/tetra/component_register.py`, `src/tetra/library.py`
- reached by: P1, P2, P3
- input: component and method name, method arguments, public property values, children state, request ID
- invariants:
  - I1 Only methods in `_public_methods` and the internal `_refresh` can be called. Enforced: `src/tetra/views.py`
    `_component_method`.
  - I2 Client data is only applied to declared public properties. Enforced: `src/tetra/components/base.py`
    `Component.from_state`.
  - I3 The decoded component is an instance of the requested component class. Enforced: `src/tetra/components/base.py`
    `Component.from_state`.
  - I4 Method calls and navigation events require a valid CSRF token. Enforced: `src/tetra/views.py`
    `_component_method`, `navigate`.
- sinks: `getattr` with the method name, `setattr` on the component and its model object, model lookups by client pk

### S2 State tokens
- paths: `src/tetra/state.py`
- reached by: P1, P2
- input: the encrypted state token; with a leaked `SECRET_KEY` also its content
- invariants:
  - I5 A token can only be decrypted with the session key and username it was created for. Enforced:
    `src/tetra/state.py` `_get_fernet_for_request`.
  - I6 Version, age, and signature are checked before the state is decompressed and unpickled. Enforced:
    `src/tetra/state.py` `decode_component`.
  - I7 Unpickling only resolves `SAFE_GLOBALS` and already imported classes of the safe base types, and never imports
    a module named by the token. Enforced: `src/tetra/state.py` `StateUnpickler.find_class`.
  - I8 The data of custom picklers passes through the same restricted unpickler. Enforced: `src/tetra/state.py`
    `StateUnpickler.persistent_load`.
  - I20 A token only changes objects that it created itself, never classes or other shared objects. Enforced:
    `src/tetra/state.py` `StateUnpickler.load_build`.
- sinks: `pickle.Unpickler.load`, `gzip.decompress`, model and QuerySet restoration, template lookup by name

### S3 File uploads
- paths: `src/tetra/utils.py`, `src/tetra/management/commands/cleanup_temp_uploads.py`
- reached by: P1, P2
- input: multipart files with name, content type, and size; JSON file objects; all other typed JSON values
- invariants:
  - I9 A server path is never taken from client JSON. Enforced: `src/tetra/utils.py` `TetraJSONDecoder.object_hook`.
  - I10 A temporary file sent earlier is only recovered from the encrypted state. Enforced:
    `src/tetra/components/base.py` `Component.from_state`.
  - I11 Temporary files get a generated name inside `TETRA_TEMP_UPLOAD_PATH`. Enforced: `src/tetra/utils.py`
    `NamedTemporaryUploadedFile`.
- sinks: file creation below `MEDIA_ROOT`, opening and deleting temporary files

### S4 WebSocket consumer and push messages
- paths: `src/tetra/consumers.py`, `src/tetra/registry.py`, `src/tetra/routing.py`, `src/tetra/dispatcher.py`, `src/tetra/models.py`, `src/tetra/components/reactive.py`, `src/tetra/components/subscription.py`
- reached by: P1, P2, P3
- input: JSON messages with type, group name, and navigation path
- deployment: origin checks and session authentication come from the ASGI configuration of the application `(assumed)`
- invariants:
  - I12 A connection without a session is closed. Enforced: `src/tetra/consumers.py` `TetraConsumer.connect`.
  - I13 Clients cannot subscribe manually to `broadcast`, `users`, session groups, or private user groups. Enforced:
    `src/tetra/consumers.py` `TetraConsumer._handle_subscribe`.
  - I14 Clients can only subscribe to registered groups that the server rendered into a component for their session and
    user. Enforced: `src/tetra/registry.py` `ChannelGroupRegistry.is_allowed`, `verify_subscription_token`.
  - I15 A reactive model only sends the fields listed in `Tetra.fields`, its ID, and its version. Enforced:
    `src/tetra/models.py` `ReactiveModel.get_tetra_update_data`.
- sinks: `group_add`, messages to all members of a group

### S5 Rendering and page injection
- paths: `src/tetra/templatetags/**`, `src/tetra/templates.py`, `src/tetra/templates/**`, `src/tetra/middleware.py`
- reached by: P1, P2
- input: public property values, attributes, Django messages, the `T-Current-URL` header
- invariants:
  - I16 Component data is escaped before it is written into an HTML attribute. Enforced:
    `src/tetra/components/base.py` `ComponentRenderer.render`.
  - I17 URL helpers that return a full path or query parameters ignore URLs of another origin. Enforced:
    `src/tetra/middleware.py` `TetraDetails.current_url_full_path`, `TetraDetails.url_query_params`.
- sinks: `mark_safe`, inline scripts, Alpine expressions in attributes

### S6 Browser runtime and router
- paths: `src/tetra/js/**`, `src/tetra/static/tetra/js/alpinejs*`, `src/tetra/router.py`, `src/tetra/components/default/**`
- reached by: P1, P2
- input: server responses, pushed data, the browser URL, route parameters
- invariants:
  - I18 Route parameters are not passed to `load()`. Components read them from `request.tetra.route_params`. Enforced:
    `src/tetra/components/default/router/__init__.py` `Router.navigate`.
- sinks: `Alpine.morph`, `document.location`, calls of component methods named by the server

### S7 Asset build
- paths: `src/tetra/build.py`, `src/tetra/conf.py`, `src/tetra/management/commands/tetrabuild.py`, `src/tetra/management/commands/runserver.py`, `src/tetra/management/commands/makemessages.py`
- reached by: P4, P5
- input: component sources, settings, the esbuild archive from the npm registry
- invariants:
  - I19 esbuild is downloaded over HTTPS in a pinned version, and its SHA-512 hash is checked before it is extracted.
    Enforced: `src/tetra/conf.py` `download_esbuild`.
- sinks: `subprocess.run`, archive extraction, recursive deletion of build directories

## Global invariants
- G1 Client data is decoded as JSON. Only the encrypted state token reaches the unpickler. Enforced:
  `src/tetra/utils.py` `from_json`, `src/tetra/state.py` `decode_component`.
