import base64
import hashlib
import io
import tarfile

import pytest

from tetra import conf


def _make_archive(path, content=b"#!/bin/sh\n"):
    with tarfile.open(path, "w:gz") as tar:
        info = tarfile.TarInfo("package/bin/esbuild")
        info.size = len(content)
        tar.addfile(info, io.BytesIO(content))


def _integrity(path):
    digest = hashlib.sha512(path.read_bytes()).digest()
    return "sha512-" + base64.b64encode(digest).decode()


def _fake_urlretrieve(source):
    def retrieve(url, dest):
        dest.write_bytes(source.read_bytes())

    return retrieve


def test_download_rejects_archive_with_wrong_hash(tmp_path, monkeypatch):
    archive = tmp_path / "evil.tgz"
    _make_archive(archive, b"malicious")
    monkeypatch.setattr(conf.urllib.request, "urlretrieve", _fake_urlretrieve(archive))

    (tmp_path / "bin").mkdir()
    dest = tmp_path / "bin" / "esbuild-linux-x64"
    with pytest.raises(ValueError, match="Integrity check failed"):
        conf.download_esbuild("linux-x64", dest)

    assert not dest.exists()
    assert not (tmp_path / "bin" / "linux-x64.tgz").exists()


def test_download_installs_archive_with_matching_hash(tmp_path, monkeypatch):
    archive = tmp_path / "good.tgz"
    _make_archive(archive)
    monkeypatch.setattr(conf.urllib.request, "urlretrieve", _fake_urlretrieve(archive))
    monkeypatch.setitem(conf.ESBUILD_INTEGRITY, "linux-x64", _integrity(archive))

    (tmp_path / "bin").mkdir()
    dest = tmp_path / "bin" / "esbuild-linux-x64"
    conf.download_esbuild("linux-x64", dest)

    assert dest.read_bytes() == b"#!/bin/sh\n"


def test_every_platform_has_a_pinned_hash():
    assert set(conf.ESBUILD_INTEGRITY) == {
        "linux-x64",
        "linux-arm64",
        "darwin-x64",
        "darwin-arm64",
        "windows-x64",
        "windows-arm64",
    }
