"""Django messages must stay in the storage until a page can show them."""

import pytest
from django.contrib import messages
from django.http import HttpResponse, HttpResponseRedirect, JsonResponse
from django.http import StreamingHttpResponse
from django.urls import path

pytestmark = [pytest.mark.django_db, pytest.mark.urls(__name__)]


def save(request, kind):
    messages.success(request, "Saved")
    return {
        "redirect": HttpResponseRedirect("/list/"),
        "json": JsonResponse({}),
        "stream": StreamingHttpResponse(["<html></html>"]),
        "error": HttpResponse("<html></html>", status=500),
    }[kind]


def show_list(request):
    return HttpResponse("<html><body></body></html>")


urlpatterns = [path("save/<kind>/", save), path("list/", show_list)]


@pytest.mark.parametrize("kind", ["redirect", "json", "stream", "error"])
def test_message_is_shown_on_the_next_page(client, kind):
    client.raise_request_exception = False
    client.get(f"/save/{kind}/")
    assert "Saved" in client.get("/list/").content.decode()
    assert "Saved" not in client.get("/list/").content.decode()
