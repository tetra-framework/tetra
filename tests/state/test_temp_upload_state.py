"""Temporary uploads are stored in the state as a reference to the file on the server."""

import os
from pathlib import Path

from django.conf import settings

from tetra.state import pickle_state, unpickle_state
from tetra.utils import NamedTemporaryUploadedFile

TEMP_DIR = Path(settings.MEDIA_ROOT) / "tetra_temp_upload"


def create_upload() -> NamedTemporaryUploadedFile:
    file = NamedTemporaryUploadedFile(
        name="a.txt", content_type="text/plain", size=7, charset="utf-8"
    )
    file.write(b"content")
    file.close()
    return file


def test_existing_file_is_restored():
    upload = create_upload()
    resumed = unpickle_state(pickle_state(upload))
    assert resumed.temporary_file_path() == upload.temporary_file_path()
    assert (resumed.name, resumed.size) == ("a.txt", 7)
    assert resumed.read() == b"content"


def test_missing_file_is_not_replaced_by_an_empty_one():
    upload = create_upload()
    state = pickle_state(upload)
    os.remove(upload.temporary_file_path())

    assert unpickle_state(state) is None
    assert list(TEMP_DIR.iterdir()) == []
