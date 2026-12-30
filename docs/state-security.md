---
title: Saved Server State and Security
---

# Saved Server State and Security

When a component is rendered, as well as making its public state available as JSON to the client, it saves its server state so that it can be resumed later. This is done using the builtin Python Pickle toolkit. The "Pickled" state is then encrypted using 128-bit AES and authenticated with HMAC via [Fernet](https://cryptography.io/en/latest/fernet/) using a key derived from your Django settings `SECRET_KEY`, the user's session id and username using [HKDF](https://cryptography.io/en/latest/hazmat/primitives/key-derivation-functions/#hkdf).

This state is then sent to the client and resubmitted back to the server for unpickling on further requests via public methods. Each time the state changes on the server a new pickled state is created and sent to the client. As soon as the session ends, e.g. after a logout, its tokens can't be used any more.

By using Pickle for the serialisation of the server state we are able to support a very broad range of object types, effectively almost anything.

It is essential that the Django `SECRET_KEY` is kept secure. It should never be checked into source controls, and ideally be stored securely by a secrets management system.

The [threat model](threat-model.md) lists who Tetra protects against, and which attacks it does not cover.

## Security Safeguards

State tokens are encrypted and signed, so a client can neither read nor change them. As a second line of defence, Tetra only unpickles types from a predefined "safe list". Unpickling a token can't import modules or call anything outside that list, and this includes the data of [custom picklers](#custom-type-serialization). It also can't change objects that exist outside of the token, like classes, model fields or enum members.

!!! warning
    The safe list is defence in depth, it does not replace a secret `SECRET_KEY`. Anyone who knows the key can still forge any component state: load any model instance, pass any arguments to `load()`, or run any database query through a forged QuerySet. If the key has leaked, [rotate it](https://docs.djangoproject.com/en/stable/ref/settings/#secret-key) immediately. Existing state tokens become invalid then.

### Safe Types

The following types are allowed by default:

**Built-in types:**
- Basic types: `str`, `int`, `float`, `bool`, `bytes`, `bytearray`, `complex`, `range`, `None`
- Collections: `list`, `dict`, `set`, `frozenset`, `tuple`
- Utilities: `slice`, `object`, `iter`, `Ellipsis`, `NotImplemented`

**Standard library types:**
- `datetime`: `datetime`, `date`, `time`, `timedelta`, `timezone`
- `zoneinfo`: `ZoneInfo`
- `decimal`: `Decimal`
- `collections`: `OrderedDict`, `defaultdict`, `Counter`, `deque`
- `itertools`: `islice`, `chain`, `cycle`, `repeat`, `count`
- `pathlib`: `PurePath`, `PurePosixPath`, `PosixPath`, `WindowsPath`
- `uuid`: `UUID`
- `enum`: all `Enum` classes, including Django's `TextChoices` and `IntegerChoices`

**Django types:**
- `django.utils.safestring`: `SafeString`, `SafeData`
- Django models
- Django QuerySets, including annotations, custom expressions, lookups and model fields

**Tetra types:**
- All Tetra component classes
- Custom types registered via the `@register_pickler` decorator

Django forms, form fields, widgets and form errors are not allowed. Create them in `load()` instead of keeping them in the state.

Classes are only found if their module is already imported, as Tetra never imports a module while unpickling. Define your enums and expressions in modules that are imported at startup, not within functions.

!!! warning
    A forged token can call the constructor of every allowed class with any arguments. This includes your own components, models, model fields, expressions, lookups and enums. Never import, open or execute something in their constructor or `__setstate__` just because an argument names it.

### Custom Type Serialization

If you need to serialize a type that is not in the safe list, register a custom pickler for it. `pickle` returns plain data that describes the object, `unpickle` gets this data back and recreates the object:

```python
from tetra.state import Pickler, register_pickler

@register_pickler(Money, b"Money")
class PickleMoney(Pickler):
    @staticmethod
    def pickle(obj):
        return {"amount": obj.amount, "currency": obj.currency}

    @staticmethod
    def unpickle(data):
        return Money(data["amount"], data["currency"])
```

The data may only contain safe types itself.

!!! danger
    Never call `pickle.loads()` in `unpickle()`: it bypasses the safe list. Picklers written for Tetra 0.10.2 or older that do this must be changed to return plain data.

!!! warning
    If you attempt to use a variable type that is not in the safe list and doesn't have a custom pickler, you will receive a `StateException` during unpickling with a message like: `"Unpickling blocked: 'module.ClassName' is not in the allowed list."`

    This is a security feature, not a bug. To resolve this, either:
    1. Use a type that is already in the safe list
    2. Register a custom pickler for your type using `@register_pickler`

As this encrypted server state was generated after the component had been passed its arguments, and after any view based authentication, it holds onto that authentication when resumed later. It is, in effect, an authentication token allowing the user to continue from that state at a later point in time. It is also possible to do further authentication within the `load()` method, or any other public method.

### Client data

On every public method call the client sends back the current values of the component's public properties alongside
the encrypted state. Only keys that are declared public properties of the component are applied; any other key (private
attributes, model fields not exposed as public, ...) is ignored and logged as a warning. File objects sent by the client
never carry a server path: temporary uploads are only recovered from the encrypted server state.

A public property that is annotated with a Django model is sent as primary key, and Tetra loads the object with the key
that the client sends back. If the property belongs to a `ModelChoiceField` of a
[FormComponent](form-components.md#model-choice-fields), only objects of the field's queryset are accepted.

!!! warning
    For all other model properties, the client can choose **any** object of that model. Check in your component if the user
    may access it, or don't make the property public.

    ```python
    class InvoiceView(Component):
        invoice: Invoice = public(None)

        @public
        def pay(self):
            if self.invoice.customer != self.request.user:
                raise PermissionDenied
    ```

## State optimizations

A number of optimizations have been made to ensure that the Pickled state is efficient and doesn't become stale. These include:

- Models are saved as just a reference to the model type and the primary key. They are then retrieved from the database when unpickling. This ensures that they always present the latest data to your public methods.

- QuerySets are saved in raw query form, not including any of the results. After unpickling, they are then lazily run to retrieve results from the database when required.

- Template Blocks passed to a component are saved as just a reference to where they originated. This is almost always possible. It includes blocks defined within a component's template, or blocks in templates loaded using a Django built-in template loader. Blocks in templates created from a string can be rendered, but not resumed.

- When a component runs its `load` method, it tracks what properties are set. These are then excluded from the data when pickling. The `load` method is re-run after unpickling using the same arguments it was originally passed, or updated arguments if it is being resumed as a child component.

## Stale State Handling

In multi-client scenarios, a component's state can become stale when database objects it references are deleted or modified by another client. Tetra handles this gracefully:

**What happens when state becomes stale:**

1. When a component method is called, Tetra attempts to restore the component state by calling its `load()` method
2. If the `load()` method fails because referenced objects no longer exist (e.g., `DoesNotExist` error), a `StaleComponentStateError` is raised
3. The server returns a **410 Gone** HTTP status with error code `"StaleComponentState"`
4. The client automatically removes the stale component from the DOM
5. A `tetra:component-stale` event is dispatched for custom handling if needed

If the state token itself can't be used any more, because it is expired or its session has ended, the server returns a
**410 Gone** with the error code `"InvalidComponentState"`. The component stays in the DOM, but the user has to reload the
page.

**Example scenario:**
```python
class TodoItem(ReactiveComponent):
    def load(self, todo_id):
        # This will raise DoesNotExist if another client deleted the todo
        self.todo = Todo.objects.get(pk=todo_id)

    @public
    def delete_item(self):
        self.todo.delete()
        self.client._removeComponent()
```

If Client A deletes a todo while Client B still has it open (and is out of sync), Client B's component will be gracefully removed when they try to interact with it.

**Custom handling:**

You can listen for the `tetra:component-stale` event to provide custom feedback to users:

```html
<div @tetra:component-stale.document="handleStaleComponent($event)">
    <!-- Your component -->
</div>
```

```javascript
function handleStaleComponent(event) {
    const message = event.detail.error.message;
    // Show a user-friendly notification
    alert(message);
}
```

See [Events](events.md#tetracomponent-stale) for more information about the `tetra:component-stale` event.