"""Types that must survive a round trip through the restricted state unpickler."""

import collections
import datetime
import decimal
import enum
import itertools
import pathlib
import sys
import uuid
import zoneinfo

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.db.models import (
    Case,
    CharField,
    Count,
    DecimalField,
    Exists,
    ExpressionWrapper,
    F,
    FilteredRelation,
    Func,
    IntegerField,
    OuterRef,
    Q,
    Subquery,
    TextChoices,
    Value,
    When,
    Window,
)
from django.db.models.functions import Cast, Coalesce, Lower, RowNumber, TruncMonth
from django.utils import timezone
from django.utils.safestring import mark_safe
from django.utils.translation import gettext_lazy as _

from tetra.state import pickle_state, unpickle_state

VIENNA = zoneinfo.ZoneInfo("Europe/Vienna")


class Color(enum.Enum):
    RED = "r"


class Holder:
    class Status(TextChoices):
        A = "a"


class CustomFunc(Func):
    function = "LOWER"


VALUES = {
    "date": datetime.date(2020, 1, 1),
    "datetime_utc": datetime.datetime(2020, 1, 1, tzinfo=datetime.timezone.utc),
    "datetime_zoneinfo": datetime.datetime(2020, 1, 1, tzinfo=VIENNA),
    "timedelta": datetime.timedelta(1),
    "decimal": decimal.Decimal("1.5"),
    "uuid": uuid.UUID(int=1),
    "path": pathlib.Path("/x"),
    "safestring": mark_safe("<b>"),
    "lazystring": _("x"),
    "defaultdict": collections.defaultdict(list, a=[1]),
    "ordereddict": collections.OrderedDict(a=1),
    "counter": collections.Counter("aab"),
    "deque": collections.deque([1]),
    "range": range(3),
    "slice": slice(1, 2),
    "set": {1},
    "frozenset": frozenset({1}),
    "bytearray": bytearray(b"x"),
    "complex": 1j,
    "ellipsis": ...,
    "notimplemented": NotImplemented,
    "class": int,
    "model_class": Group,
    "enum": Color.RED,
    "nested_choices": Holder.Status.A,
    "q": Q(a=1) | ~Q(b=2),
}


@pytest.mark.parametrize("key", VALUES)
def test_value_round_trip(key):
    assert unpickle_state(pickle_state([VALUES[key]])) == [VALUES[key]]


@pytest.mark.skipif(
    sys.version_info >= (3, 14), reason="Python 3.14 can't pickle itertools objects"
)
def test_exhausted_iterator_round_trip():
    iterator = itertools.islice((i for i in [1]), 5)
    list(iterator)
    assert list(unpickle_state(pickle_state(iterator))) == []


def users():
    return get_user_model().objects.all()


QUERYSETS = {
    "all": lambda: users(),
    "none": lambda: users().none(),
    "filter": lambda: users()
    .filter(username__icontains="a", pk__in=[1, 2])
    .exclude(is_staff=True),
    "q_slice": lambda: users()
    .filter(Q(username="a") | ~Q(email="b"))
    .order_by("-username")[:5],
    "join": lambda: users().filter(groups__name="x").distinct(),
    "foreign_key": lambda: Permission.objects.filter(
        content_type__app_label="auth"
    ).select_related("content_type"),
    "annotate": lambda: users()
    .annotate(n=Count("groups"), low=Lower("username"), c=Coalesce("email", Value("x")))
    .filter(n__gt=0, low=F("username")),
    "aggregate_filter": lambda: users().annotate(
        n=Count("groups", filter=Q(groups__name="x"))
    ),
    "case": lambda: users().annotate(
        z=Case(When(is_staff=True, then=Value(1)), default=Value(0))
    ),
    "subquery": lambda: users()
    .filter(Exists(Group.objects.filter(user=OuterRef("pk"))))
    .annotate(g=Subquery(Group.objects.values("name")[:1])),
    "queryset_value": lambda: users().filter(groups__in=Group.objects.filter(name="x")),
    "values": lambda: users().values("username").annotate(n=Count("id")),
    "values_list": lambda: users().values_list("username", Lower("username")),
    "values_list_named": lambda: users().values_list("username", named=True),
    "values_list_flat": lambda: users().values_list("username", flat=True),
    "dates": lambda: users().dates("date_joined", "month"),
    "only": lambda: users().only("username"),
    "union": lambda: users().filter(pk=1).union(users().filter(pk=2)),
    "extra": lambda: users().extra(where=["1=1"]),
    "reverse_relation": lambda: Group.objects.filter(user__username="a"),
    "exclude_relation": lambda: users().exclude(groups__name="x"),
    "enum": lambda: users().filter(username=Holder.Status.A),
    "zoneinfo": lambda: users().filter(date_joined__lt=timezone.localtime()),
    "trunc": lambda: users().annotate(m=TruncMonth("date_joined", tzinfo=VIENNA)),
    "cast": lambda: users().annotate(v=Cast("id", CharField(max_length=5))),
    "wrapper": lambda: users().annotate(
        v=ExpressionWrapper(
            F("id") * 2, output_field=DecimalField(max_digits=5, decimal_places=2)
        )
    ),
    "output_field": lambda: users().annotate(v=Value(1, output_field=IntegerField())),
    "window": lambda: users().annotate(r=Window(RowNumber(), order_by=F("id").asc())),
    "custom_function": lambda: users().annotate(v=CustomFunc("username")),
    "filtered_relation": lambda: users()
    .annotate(g=FilteredRelation("groups", condition=Q(groups__name="x")))
    .filter(g__isnull=False),
}


@pytest.mark.django_db
@pytest.mark.parametrize("evaluated", [False, True])
@pytest.mark.parametrize("key", QUERYSETS)
def test_queryset_round_trip(key, evaluated):
    get_user_model().objects.create(username="a")
    queryset = QUERYSETS[key]()
    if evaluated:
        list(queryset)
    resumed = unpickle_state(pickle_state({"qs": queryset}))["qs"]
    if key != "none":  # has no SQL
        assert str(resumed.query) == str(queryset.query)
    assert list(resumed) == list(queryset)
