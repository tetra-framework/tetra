import gzip
import base64
import json
import logging
import pickle
import time
import hmac
import hashlib
import sys
from copy import copy
from enum import Enum
from functools import lru_cache
from importlib import import_module
from typing import Any, TYPE_CHECKING
from types import FunctionType, MethodType
from io import BytesIO
from zoneinfo import ZoneInfo

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from django.conf import settings
from django.core.exceptions import FieldDoesNotExist
from django.db.models.query import (
    FlatValuesListIterable,
    NamedValuesListIterable,
    QuerySet,
    ValuesIterable,
    ValuesListIterable,
)
from django.db.models import Field, Lookup, Model
from django.db.models.expressions import BaseExpression
from django.db.models.fields import _load_field
from django.db.models.fields.files import FieldFile, FileField
from django.http import HttpRequest
from django.template import RequestContext, engines
from django.template.loader_tags import BlockNode
from django.utils.functional import Promise, SimpleLazyObject, LazyObject

from .exceptions import ComponentError
from .utils import isclassmethod, NamedTemporaryUploadedFile
from .templates import InlineOrigin

if TYPE_CHECKING:
    from tetra.components import BasicComponent, Component


# Global flags to avoid circular imports
loading_libraries = False
find_libraries_done = False

# State protocol version for security migrations
STATE_VERSION = 2

# Default state token expiration time in seconds (24 hours)
# Can be overridden via TETRA_STATE_MAX_AGE in Django settings
DEFAULT_STATE_MAX_AGE = 24 * 60 * 60


def get_state_max_age() -> int:
    """Get the state token max age from Django settings (lazy evaluation)."""
    from django.conf import settings

    return getattr(settings, "TETRA_STATE_MAX_AGE", DEFAULT_STATE_MAX_AGE)


class StateException(Exception):
    pass


logger = logging.getLogger(__name__)
picklers_by_type = {}
picklers_by_prefix = {}


class Pickler:
    """Base class for picklers.

    Define pickle and unpickle methods in a subclass and register it with
    the `register_pickler` decorator, e.g.

    ```python
    @register_pickler(MyObject, b"MyObject")
    ```

    `pickle` returns plain data (dicts, lists, strings, model classes, ...) that
    describes the object, `unpickle` gets that data back and recreates the object.
    The data itself passes through `StateUnpickler`, so it may only contain safe types.

    Never call `pickle.loads()` in `unpickle`: it bypasses the safe list.
    """

    @staticmethod
    def pickle(obj: Any) -> Any | None:
        pass

    @staticmethod
    def unpickle(data: Any) -> Any:
        pass


def register_pickler(obj_type, prefix: bytes):
    """Decorator for registering classes as picklers.

    See [Pickler](Pickler) class on how to implement a pickler.
    """

    def dec(cls):
        cls.obj_type = obj_type
        cls.prefix = prefix
        picklers_by_type[obj_type] = cls
        picklers_by_prefix[prefix] = cls
        return cls

    return dec


def resolve_lazy_object(lazy_object: Model | LazyObject) -> Model:
    """If it's a SimpleLazyObject, resolve it by accessing the underlying object."""
    if isinstance(lazy_object, SimpleLazyObject):
        return lazy_object._wrapped
    return lazy_object


# ----------- Picklers ------------
# see https://tetra.readthedocs.io/en/stable/state-security/


QUERYSET_ITERABLES = {
    iterable.__name__: iterable
    for iterable in (
        ValuesIterable,
        ValuesListIterable,
        NamedValuesListIterable,
        FlatValuesListIterable,
    )
}


@register_pickler(QuerySet, b"QuerySet")
class PickleQuerySet(Pickler):
    @staticmethod
    def pickle(qs: QuerySet) -> dict | None:
        return {
            "model": qs.model,
            "query": qs.query,
            "iterable": qs._iterable_class.__name__,
            "fields": qs._fields,
        }

    @staticmethod
    def unpickle(data: dict) -> Any:
        qs = data["model"].objects.all()
        qs.query = data["query"]
        # e.g. values_list() returns other rows than values() for the same query
        if data.get("iterable") in QUERYSET_ITERABLES:
            qs._iterable_class = QUERYSET_ITERABLES[data["iterable"]]
            qs._fields = data["fields"]
        return qs


@register_pickler(Model, b"Model")
class PickleModel(Pickler):
    @staticmethod
    def pickle(obj: Model) -> dict | None:
        return {
            "class": type(obj),
            "pk": obj.pk,
        }

    @staticmethod
    def unpickle(data: dict) -> Model | None:
        model = data["class"]
        try:
            return model.objects.get(pk=data["pk"])
        except model.DoesNotExist:
            return None


@register_pickler(FieldFile, b"FieldFile")
class PickleFieldFile(Pickler):
    @staticmethod
    def pickle(obj: FieldFile) -> dict | None:
        return {
            "model": type(obj.instance),
            "pk": obj.instance.pk,
            "field_name": obj.field.name,
            "name": obj.name,
        }

    @staticmethod
    def unpickle(data: dict) -> FieldFile | None:
        model, field_name = data["model"], data["field_name"]
        # Never pass any other name to getattr: it would return e.g. bound methods.
        try:
            is_file_field = issubclass(model, Model) and isinstance(
                model._meta.get_field(field_name), FileField
            )
        except (TypeError, FieldDoesNotExist):
            is_file_field = False
        if not is_file_field:
            raise StateException(f"'{field_name}' is not a FileField of {model!r}.")

        try:
            instance = model.objects.get(pk=data["pk"])
        except (model.DoesNotExist, AttributeError):
            return None

        field_file = getattr(instance, field_name)
        if data["name"]:
            field_file.name = data["name"]
        return field_file


@register_pickler(NamedTemporaryUploadedFile, b"NamedTemporaryUploadedFile")
class PickleNamedTemporaryUploadedFile(Pickler):
    @staticmethod
    def pickle(file: NamedTemporaryUploadedFile) -> dict | None:
        # return a reference to file's temporary location
        return {
            "name": file.name,
            "size": file.size,
            "content_type": file.content_type,
            "temp_path": file.temporary_file_path(),
        }

    @staticmethod
    def unpickle(data: dict) -> NamedTemporaryUploadedFile | None:
        file = NamedTemporaryUploadedFile(
            name=data["name"],
            size=data["size"],
            content_type=data["content_type"],
            charset=settings.DEFAULT_CHARSET,
            temp_path=data["temp_path"],
            create_file=False,
        )
        # The temporary file may have been moved or removed in the meantime.
        return file if file.file is not None else None


@register_pickler(BlockNode, b"BlockNode")
class PickleBlockNode(Pickler):
    @staticmethod
    def pickle(obj: BlockNode) -> dict | None:
        origin = getattr(obj, "origin", None)
        data = {"block_path_key": getattr(obj, "_path_key", None)}
        if isinstance(origin, InlineOrigin):
            data["component"] = origin.component
        else:
            data["template_name"] = getattr(origin, "template_name", None)
        return data

    @staticmethod
    def unpickle(data: dict) -> BlockNode:
        if "component" in data:
            template = data["component"]._template
        elif data["template_name"]:
            template = engines["django"].engine.get_template(data["template_name"])
        else:
            raise StateException(
                "Slot content comes from a template without a name, so it cannot be "
                "restored. Load the template from a file instead of a string."
            )
        try:
            return template.blocks_by_key[data["block_path_key"]]
        except KeyError:
            raise StateException(
                f"Block '{data['block_path_key']}' not found in template "
                f"'{template.name}'. The template may have changed, reload the page."
            )


skip_check = {
    str,
    bytes,
    int,
    float,
    bool,
    dict,
    list,
    set,
    frozenset,
    tuple,
    range,
    bytes,
    bytearray,
    complex,
    type(None),
}


class StatePickler(pickle.Pickler):
    """Custom pickler for serializing component state with support for special object types.

    Extends pickle.Pickler to handle Django-specific objects and custom types that require
    special serialization logic. Uses registered picklers to serialize objects that cannot
    be pickled using standard pickle mechanisms.
    """

    def persistent_id(self, obj) -> tuple[bytes, Any] | None:
        """Generate a persistent ID for objects requiring custom serialization.

        This method is called by the pickle module for each object during serialization.
        It determines whether an object needs custom handling and returns a persistent ID
        that can be used to reconstruct the object during unpickling.

        The method performs the following steps:
        1. Skips basic types that can be pickled normally
        2. Resolves lazy objects before pickling
        3. Finds and applies appropriate custom picklers for registered types

        Args:
            obj: The object to be pickled. Can be any Python object.

        Returns:
            tuple[bytes, Any] | None: A persistent ID in the format (prefix, data) if a custom
                pickler is found and successfully serializes the object, None otherwise.
                The data is part of the same pickle stream, not a nested pickle.
                When None is returned, the standard pickle mechanism is used.
        """
        if type(obj) in skip_check:
            return None

        # for LazyObjects, resolve them before pickling
        obj = resolve_lazy_object(obj)

        pickler = None
        if type(obj) in picklers_by_type:
            pickler = picklers_by_type[type(obj)]
        else:
            for obj_type, pickler_option in picklers_by_type.items():
                if isinstance(obj, obj_type):
                    pickler = pickler_option
        if pickler:
            data = pickler.pickle(obj)
            if data is not None:
                return pickler.prefix, data

        return None

    def reducer_override(self, obj):
        """Resolve Django lazy objects (e.g. gettext_lazy) to their actual
        values so the unpickler never encounters _lazy_proxy_unpickle."""
        if isinstance(obj, Promise):
            # Force-evaluate the lazy object by calling str() on it.
            # This covers gettext_lazy and other lazy string wrappers.
            return str, (str(obj),)
        if isinstance(obj, ZoneInfo):
            # ZoneInfo pickles itself using `getattr`, which must never be unpickled.
            return ZoneInfo, (obj.key,)
        return NotImplemented


class StateUnpickler(pickle._Unpickler):
    """
    Restricted unpickler that only allows known types to be unpickled, and only allows
    objects to be changed that the token created itself.

    This is defence in depth: state tokens are encrypted and signed, but if the
    SECRET_KEY leaks, a forged token must not be able to import modules or to call
    anything outside the safe list. It can still contain any forged state.

    This extends the Python implementation of the unpickler, as opcodes can't be
    overridden in the C implementation (`pickle.Unpickler`).
    """

    dispatch = pickle._Unpickler.dispatch.copy()

    # Explicitly allowed globals per module. A token can call each of them with any
    # arguments, so its code (for classes: the constructor and `__setstate__`) must be
    # harmless then. Never add `getattr`, `type` or anything that loads by name.
    SAFE_GLOBALS = {
        "builtins": {
            "list",
            "dict",
            "set",
            "frozenset",
            "tuple",
            "str",
            "int",
            "float",
            "bool",
            "bytes",
            "bytearray",
            "complex",
            "range",
            "Ellipsis",
            "NotImplemented",
            "slice",
            "object",
            "iter",
        },
        "datetime": {"datetime", "date", "time", "timedelta", "timezone"},
        "zoneinfo": {"ZoneInfo"},
        "decimal": {"Decimal"},
        "collections": {"OrderedDict", "defaultdict", "Counter", "deque"},
        "pathlib": {"PurePath", "PurePosixPath", "PosixPath", "WindowsPath"},
        # Python 3.13 only
        "pathlib._local": {"PurePath", "PurePosixPath", "PosixPath", "WindowsPath"},
        "uuid": {"UUID"},
        "itertools": {"islice", "chain", "cycle", "repeat", "count"},
        "django.utils.safestring": {"SafeString", "SafeData"},
        # Internals of a QuerySet's query. Don't allow `RawQuery` here: it executes any
        # SQL statement as soon as it is iterated.
        "django.db.models.sql.query": {"Query"},
        "django.db.models.sql.where": {
            "WhereNode",
            "NothingNode",
            "ExtraWhere",
            "SubqueryConstraint",
        },
        "django.db.models.sql.datastructures": {"BaseTable", "Join"},
        "django.db.models.query_utils": {"Q", "FilteredRelation"},
        "django.db.models.expressions": {"F", "OuterRef", "ResolvedOuterRef"},
        "django.db.models.fields": {"_load_field", "_empty", "NOT_PROVIDED"},
        "django.db.models.fields.reverse_related": {
            "ForeignObjectRel",
            "ManyToOneRel",
            "OneToOneRel",
            "ManyToManyRel",
        },
        "django.db.models.deletion": {
            "CASCADE",
            "PROTECT",
            "RESTRICT",
            "SET_NULL",
            "SET_DEFAULT",
            "DO_NOTHING",
        },
        "django.core.validators": {
            "MaxLengthValidator",
            "MinLengthValidator",
            "MaxValueValidator",
            "MinValueValidator",
            "DecimalValidator",
        },
    }

    def __init__(self, file: BytesIO):
        super().__init__(file)
        # Objects (by ID) that may be used outside of this token, e.g. model fields.
        self._shared_objects = {}

    def _mark_shared(self, obj: Any) -> Any:
        self._shared_objects[id(obj)] = obj
        return obj

    def _load_field(self, *args) -> Any:
        return self._mark_shared(_load_field(*args))

    def load_build(self) -> None:
        """Set the state of an object, but never of one that the process shares.

        Otherwise, a forged token could change e.g. a component class for all users.
        """
        obj = self.stack[-2]
        if (
            isinstance(obj, (type, FunctionType, MethodType, Enum))
            or id(obj) in self._shared_objects
        ):
            raise StateException(
                f"Unpickling blocked: a shared '{type(obj).__name__}' object must not be "
                "changed by a state token."
            )
        super().load_build()

    dispatch[pickle.BUILD[0]] = load_build

    def find_class(self, module: str, name: str) -> Any:
        """Return the requested global if it is allowed, raise StateException if not.

        Apart from the modules in SAFE_GLOBALS, nothing is ever imported here, as
        importing a module already executes its code.
        """
        if name in self.SAFE_GLOBALS.get(module, ()):
            obj = getattr(import_module(module), name)
            return self._load_field if obj is _load_field else obj

        try:
            # Nested classes have dotted names, e.g. "MyModel.Status". Don't use getattr:
            # it would run a module's `__getattr__`, which may import other modules.
            cls = sys.modules[module]
            for part in name.split("."):
                cls = vars(cls)[part]
        except (KeyError, TypeError):
            cls = None

        # Only accept classes at the place where they are defined, not where they
        # happen to be imported.
        if (
            isinstance(cls, type)
            and cls.__module__ == module
            and cls.__qualname__ == name
            and self._is_safe_class(cls)
        ):
            return cls

        raise StateException(
            f"Unpickling blocked: '{module}.{name}' is not in the allowed list. "
            f"If you need to serialize this type, register a custom pickler."
        )

    def _is_safe_class(self, cls: type) -> bool:
        from .components import BasicComponent

        return issubclass(
            cls, (BasicComponent, Model, Field, BaseExpression, Lookup, Enum)
        )

    def persistent_load(self, persistent_id: tuple[bytes, Any] | None) -> Any | None:
        """Handle custom persistent IDs from registered picklers."""
        if not persistent_id:
            return None
        try:
            prefix, data = persistent_id
            if prefix in picklers_by_prefix:
                pickler = picklers_by_prefix[prefix]
                return self._mark_shared(pickler.unpickle(data))
        except Exception as e:
            raise StateException(f"Failed to unpickle custom type: {e}")
        raise StateException(
            f"Unknown persistent ID prefix: {prefix!r}. "
            "This could indicate a corrupted or tampered state token."
        )


@lru_cache(maxsize=1)
def _get_state_signature_key() -> bytes:
    """Generate a cryptographic key used to verify the integrity of Tetra component
    state signatures."""
    """Get a separate key for state signature verification."""
    key_material = settings.SECRET_KEY.encode() + b"tetra-state-signature"
    return hashlib.sha256(key_material).digest()


def _sign_state(data: bytes, timestamp: int, version: int) -> str:
    """Create an HMAC signature for the state data."""
    key = _get_state_signature_key()
    message = f"{version}:{timestamp}:".encode() + data
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def _verify_signature(
    data: bytes, timestamp: int, version: int, signature: str
) -> bool:
    """Verify the HMAC signature of state data."""
    expected = _sign_state(data, timestamp, version)
    return hmac.compare_digest(expected, signature)


def pickle_state(obj) -> bytes:
    out = BytesIO()
    try:
        StatePickler(out).dump(obj)
    except pickle.PicklingError as e:
        raise ComponentError(f"Failed to pickle state for {obj}: {e}")
    return out.getvalue()


def unpickle_state(data) -> Any | None:
    return StateUnpickler(BytesIO(data)).load()


def _get_fernet_for_request(request: HttpRequest) -> Fernet:
    if hasattr(request, "_tetra_state_fernet") and request._tetra_state_fernet:
        return request._tetra_state_fernet
    # Get the user before the session key: this loads the session, which drops an
    # invalid session key.
    username = request.user.get_username() if request.user.is_authenticated else None
    if not request.session.session_key:
        request.session.create()
    # JSON keeps both values apart, simply joining them would be ambiguous.
    salt = json.dumps([request.session.session_key, username])
    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt.encode(),
        info=b"tetra-state",
    )
    key = base64.urlsafe_b64encode(hkdf.derive(settings.SECRET_KEY.encode()))
    fernet = Fernet(key)
    request._tetra_state_fernet = fernet
    return fernet


# These are the default context vars from BaseContext RequestContext, and few extra
keys_to_remove_from_context = [
    "True",
    "False",
    "None",
    "csrf_token",
    "request",
    "user",
    "perms",
    "messages",
    "DEFAULT_MESSAGE_LEVELS",
    "template",
    "_template",
]


def encode_component(component: "BasicComponent") -> str:
    """
    Serializes a component with its server state into an encrypted state token.

    The token includes:
    - State version for future security migrations
    - Timestamp for expiration checks
    - HMAC signature for integrity verification
    - Gzip compression for efficiency
    - Fernet encryption for confidentiality
    """
    fernet = _get_fernet_for_request(component.request)

    # TODO: this should be in component.__getstate__
    # We don't need a full context stack and don't want a RequestContext
    # TODO: in future would be better to patch RequestContext to keep track of what
    #  it adds that then they can be easily removed.
    original_context = component._context
    context = copy(original_context) or {}
    if isinstance(context, RequestContext):
        # Remove the top to layer of the context dicts:
        # 0: is the template defaults (True, False, None etc.)
        # 1: is the context added by RequestContext
        context.dicts = context.dicts[2:]
    if hasattr(context, "flatten"):
        context = context.flatten()
    for key in keys_to_remove_from_context:
        context.pop(key, None)
    for key in dir(component):
        # Remove vars from context that are filled from the component
        if not (
            key.startswith("_")
            or isclassmethod(getattr(component.__class__, key, None))
        ):
            context.pop(key, None)
    component._context = context

    pickled_state = pickle_state(component)
    component._context = original_context

    # Compress the pickled state
    compressed_state = gzip.compress(pickled_state)

    # Add timestamp and version for security
    timestamp = int(time.time())

    # Create signature for integrity verification
    signature = _sign_state(compressed_state, timestamp, STATE_VERSION)

    # Build the state envelope: version:timestamp:signature:compressed_data
    envelope = f"{STATE_VERSION}:{timestamp}:{signature}:".encode() + compressed_state

    # Encrypt the entire envelope
    state_token = fernet.encrypt(envelope).decode()
    return state_token


def decode_component(state_token: str, request: HttpRequest) -> "Component":
    """
    Deserializes a pickled state token into a component, resuming its state.

    This function:
    1. Decrypts the token using the session-specific Fernet key
    2. Verifies the state version
    3. Checks the timestamp for expiration
    4. Verifies the HMAC signature for integrity
    5. Decompresses and unpickles the state

    Raises:
        StateException: If the token is expired, corrupted, or has invalid signature
        ComponentError: If the state cannot be unpickled
    """
    fernet = _get_fernet_for_request(request)

    try:
        # Decrypt the token
        envelope = fernet.decrypt(state_token.encode())
    except Exception as e:
        raise StateException(f"Failed to decrypt state token: {e}")

    # Parse the envelope: version:timestamp:signature:compressed_data
    try:
        # Find the colons that separate header fields
        first_colon = envelope.find(b":")
        second_colon = envelope.find(b":", first_colon + 1)
        third_colon = envelope.find(b":", second_colon + 1)

        if first_colon == -1 or second_colon == -1 or third_colon == -1:
            raise StateException("Invalid state token format")

        version = int(envelope[:first_colon].decode())
        timestamp = int(envelope[first_colon + 1 : second_colon].decode())
        signature = envelope[second_colon + 1 : third_colon].decode()
        compressed_state = envelope[third_colon + 1 :]

    except (ValueError, UnicodeDecodeError) as e:
        raise StateException(f"Failed to parse state token header: {e}")

    # Check version compatibility
    if version != STATE_VERSION:
        raise StateException(
            f"State version mismatch: expected {STATE_VERSION}, got {version}. "
            "The page may need to be refreshed."
        )

    # Check expiration
    current_time = int(time.time())
    age = current_time - timestamp
    max_age = get_state_max_age()
    if age > max_age:
        raise StateException(
            f"State token expired (age: {age}s, max: {max_age}s). "
            "Please refresh the page."
        )

    # Verify signature
    if not _verify_signature(compressed_state, timestamp, version, signature):
        raise StateException(
            "State token signature verification failed. "
            "The token may have been tampered with."
        )

    # Decompress and unpickle
    pickled_state = gzip.decompress(compressed_state)
    # raises StateException if unpickling did not work:
    component: Component = unpickle_state(pickled_state)

    return component
