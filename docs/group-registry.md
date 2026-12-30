### WebSocket Group Registry

Tetra uses a "deny-by-default" strategy for WebSocket group subscriptions to enhance security. This prevents clients from guessing and subscribing to sensitive internal groups.

A client can only subscribe to a group if both conditions are met:

1. The group is registered in the `group_registry`.
2. The client sends a valid [subscription token](#subscription-tokens) for this group.

Registration alone does not grant access to a group.

#### Subscription Tokens

When a `ReactiveComponent` is rendered, Tetra adds a signed token for its subscription group to the HTML, and the client
sends it when it subscribes. The token is bound to the group, the session and the user, so it is useless for other
groups and other clients. Clients can't create tokens themselves.

**Whoever gets a component rendered may subscribe to its group.** Authorization therefore belongs into the component's
`load()` method or into the view. Raise an exception there if the user must not see the data:

```python
from django.core.exceptions import PermissionDenied

class PatientDetail(ReactiveComponent):
    def load(self, patient):
        if not self.request.user.has_perm("myapp.view_patient", patient):
            raise PermissionDenied
        self.patient = patient

    def get_subscription(self):
        return self.patient.get_tetra_instance_channel()
```

Don't build the group name from a [public attribute](components.md#public-attributes) without checking its value in
`get_subscription()`: clients can change public attributes, and would get a token for any group they like.

Tokens have no expiry date, and an existing subscription stays active until the client unsubscribes or disconnects, or
until the [login is revoked](reactive-components.md#logout-and-revoked-logins).

!!! warning "Reload the page after login or logout"
    A login or logout changes the session and the user. A logout closes the open WebSocket connection. After a login, it
    still uses the old session and user until the page is reloaded, and rejects the tokens of all components that are
    rendered afterwards.

#### Automatic Registration

##### Reactive Models
`ReactiveModel` automatically registers its collection group and an instance group pattern upon initialization. 

For a model named `MyModel` in an app called `myapp`:
*   `myapp.mymodel`: The collection group (e.g., for `component_created` events).
*   `myapp.mymodel.*`: A regex pattern matching any instance of that model (e.g., `myapp.mymodel.123`).

This ensures that reactive components can subscribe to these groups without any manual configuration from the developer.

#### Automated Groups (Exempt from Registry)

Certain groups follow an automated scheme and do not require registration in the `group_registry`. The `TetraConsumer` handles these with specific logic, and auto-joins clients to them upon connection. **Manual subscription to these groups is explicitly blocked** for security and to maintain their automated behavior:

*   **`broadcast`**: Public group for *any client*
*   **`users`**: All *authenticated users*
*   **`session.{session_key}`**: The current session of the user (e.g., one or more browser tabs)
*   **`{user_prefix}.{user_id}`**: (e.g., `auth.user.1`) The private user group for one user

#### Manual Registration

If you need to use custom groups for your application (e.g., a chat room or a specific notification channel), you must register them in the `group_registry` before a client can subscribe to them. A good place to do this is in your `AppConfig.ready()` method.

You can register exact group names or regex patterns.

##### Registering an Exact Group Name

```python
from tetra.registry import channels_group_registry

channels_group_registry.register("chatroom.lobby")
```

##### Registering a Pattern

```python
import re
from tetra.registry import channels_group_registry

# Allows any group starting with "chatroom."
channels_group_registry.register(re.compile(r"^chatroom\..+$"))
```

#### Subscription Errors

If a client attempts to subscribe to a group that is not registered (and not one of the exempted automated groups), the subscription will be denied.

*   **Server-side**: A warning will be logged: `Subscription to unregistered group 'group_name' blocked.`
*   **Client-side**: The subscription request will return an error status with the message `"Subscription group is not registered"`.

If the token is missing or invalid, the subscription is denied as well:

*   **Server-side**: A warning will be logged: `Subscription to group 'group_name' with an invalid token blocked.`
*   **Client-side**: The subscription request will return an error status with the message
    `"Invalid subscription token, reload the page"`.
