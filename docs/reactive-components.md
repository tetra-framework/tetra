---
title: Reactive components
---
# Reactive components

Tetra optionally features async, bidirectional communication using Django channels/websockets. You can use that in "Reactive components" that maintain a long-lasting HTTP connection to the server.

Reactive components can (as the name may suggest) *react* to events that are triggered on the server. This way, a component displayed on multiple clients can synchronously be changed when a server side event occurs.

## Setup

To use reactive components, you need to install and configure Django Channels, Redis, and an ASGI capable server. See the [Installation guide](install.md#for-reactive-components) for detailed setup instructions.

!!! note
    Tetra automatically detects whether Django Channels is installed and properly configured in your project. When WebSocket support is not available, Tetra logs a warning to your configured logging mechanism and proceeds without websockets functionality.

!!! info "WebSocket connections are established on-demand"
    WebSocket connections are only established when a page **actually renders** a `ReactiveComponent`. If you have reactive components defined in your codebase but don't use them on a particular page, no WebSocket connection will be initiated. This minimizes overhead on pages that don't require real-time updates.


## Creating reactive components
To make a **component** reactive, inherit from `ReactiveComponent` instead of `Component`:

```python
from tetra import ReactiveComponent, public
from .models import BreakingNews


class NewsTicker(ReactiveComponent):
    headline = public("")
    # this component always subscribes to one channel: "news.updates"
    subscription = "news.updates"

    def load(self, *args, **kwargs) -> None:
        # Fetch the latest news headline from database
        news = BreakingNews.objects.order_by('?').first()
        if news:
            self.headline = news.title
```

You can then manually send data to the "news.updates" channel, see [Component Dispatcher](#component-dispatcher) below.

## Reactive Models

You can make your Django **models** reactive by inheriting from `ReactiveModel`. This automatically sends WebSocket notifications to predefined channel groups when a model instance is saved, updated, or deleted.

See the [Reactive Models](reactive-models.md) section for more information.

## Online/offline Status

Tetra provides a built-in mechanism to track the online/offline status of the client, which is especially useful for reactive components.

See the [Online Status](online-status.md) section for more information.

## Component Dispatcher

Use `ComponentDispatcher` to push updates from anywhere in your Django application (e.g., in views, tasks, or signals).
The dispatcher is called asynchronously and needs to be wrapped in an async context manager if called from a sync function.

```python
from tetra.dispatcher import ComponentDispatcher
from asgiref.sync import async_to_sync

# Async:
await ComponentDispatcher.data_changed("chat.room.general", data={
    "message": "Hello world!"
})

# Sync:
async_to_sync(ComponentDispatcher.data_changed)("chat.room.general", data={
    "message": "Hello world!"
})
```

Here, all clients that are subsribed to the "chat.room.general" group will receive the updated data 
`{"message": "Hello world!"}`. Tetra automatically tries to match the data format into you component's public properties,
so your receiving component should have a `message` property in this case, which will be updated.

## Channel subscriptions

Tetra automatically manages WebSocket groups for common scenarios.

When a client connects, it is auto-subscribed to:

**User group**: `auth.user.{user_id}` 
: e.g. `auth.user.7`. Reaches all sessions for a specific user. Anonymous users are not subscribed to this group.

**Session group**: `session.{session_key}`
: Reaches all tabs in a single browser session.

**Broadcast group**: `broadcast`
: Reaches every connected client. **Don't overuse it.** It's helpful for global status updates, anonymous news tickers, or system alerts like `"Warning! Shutdown planned in 2 minutes."`



### Logout and revoked logins
When a user logs out, Tetra closes all WebSocket connections of this session at once. For all other changes (password
changed, user deactivated or deleted, session deleted), Tetra checks the login of an open connection before it delivers
a message, at most once per 60 seconds, and closes the connection if the login is no longer valid. The check uses the
Django session, so users that a custom ASGI middleware authenticates without a session login are disconnected as well.

### Subscriptions
Define the channel a component should listen to by setting the `subscription` attribute or overriding `get_subscription()`:

```python
class NewsTicker(ReactiveComponent):
    # Fixed subscription
    subscription = "news.updates"
    
    # Or dynamically:
    def get_subscription(self):
        return f"news.{self.category}"
```

When Tetra renders the component, it adds a signed token for this group to the HTML. Clients can only subscribe with a
valid token, so **whoever gets the component rendered may subscribe to its group**. Check permissions in `load()` or in
the view, before the component is rendered. See [subscription tokens](group-registry.md#subscription-tokens).

### Manual updates and notifications
You can push custom data or trigger events on the client:

#### Updating public properties

```python
await ComponentDispatcher.data_changed("news.updates", data={"headline": "Breaking News!"})
```
This updates the matching public property on all components subscribed to the group.

#### Sending notifications
```python
await ComponentDispatcher.notify(
    group="broadcast", 
    event_name="tetra:alert", 
    data={"message": "System shutdown in 5m"}
)
```
This dispatches a custom JavaScript event on the client that components can listen to using `@public.listen`.

### Adding and removing components

#### Dynamic list updates
When using `ReactiveModel`, Tetra automatically handles list updates via the collection channel. But you can also trigger this manually:

```python
# Triggers a component refresh on the parent component (that listens on "demo.todo")
# Each TodoItem listens on "demo.todo.{pk}"
await ComponentDispatcher.component_created("demo.todo", data={"pk": 123})
```

#### Removing components
To remove a specific component by its `component_id`:
```python
await ComponentDispatcher.component_removed(group="todos", component_id="tk_1")
```

To remove all components subscribed to a specific *target group* (e.g., removing one ToDo item from a list):
```python
# Notifies "demo.todo" to remove components subscribed to "demo.todo.234"
await ComponentDispatcher.component_removed(
    group="demo.todo",
    target_group="demo.todo.234"
)
```
The *group* is the channel name the message is sent to. You can select the component to delete by *component_id* or *target_group*.
With a *target_group*, the components that are subscribed to *group* are refreshed too, as they may render the removed
item themselves.

Every reactive component also has a public `remove_component()` method, which removes it in all tabs of the current
session. To remove a component for other users, use the dispatcher with a *target_group*.


## Channel group naming conventions

Each client *automatically* subscribes to three groups:

* `{app_label}.{model_name}.{user.id}` (e.g. `auth.user.7`)
* `session.{session_key}`
* `broadcast`

You can additionally use your own structure for group channels but try to be consistent. Use hierarchical channel group names for better organization:

### Model-specific subgroup
* `auth.user.456.notifications`

### Room/group  
* `chat.room.general`
* `chat.room.developers`
* `chat.room.7825876283765`

### Topic-based
* `news.breaking`
* `news.sports`
* `news.weather`
* `patient.239.file_list`

### Public broadcast
* `system.alerts`


## Performance tips

- **On-demand WebSockets**: WebSocket connections are only established when pages render `ReactiveComponent` instances. No reactive components on the page = no WebSocket overhead.
- **Limit subscriptions**: Only subscribe to channels you actually need
- **Use specific channels**: Avoid creating and sending to broad channels that generate too many events
- **Clean up**: Unsubscribe when components are destroyed
- **Avoid circle event storms**: Don't save models in components that trigger updates on components that trigger updates on models that... You get the point.

Tetra does its best to avoid:
- **unnecessary updates**: you have fine-grained control over which components receive updates by subscribing to specific channels, and much more. 
- **message echoing**: websocket messages sent to the same client where the originating request came from, targeting the originating component, are ignored

Nevertheless, Tetra is not a silver bullet. So choose your architecture wisely.

## Debugging

### Django server

You can enable WebSocket specific logging, if you do not already log everything:

```python
# settings.py
LOGGING = {
    'loggers': {
        'tetra.consumers': {
            'level': 'DEBUG',
            'handlers': ['console'],
        },
    },
}
```

### Client / Browser

Monitor WebSocket connections/messages in browser developer tools (F12) under the Network tab.
