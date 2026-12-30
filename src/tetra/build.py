import itertools
import os
import shutil
import glob
from django.conf import settings
from tetra import Library


def get_all_libraries() -> list[Library]:
    return list(
        itertools.chain.from_iterable(d.values() for d in Library.registry.values())
    )


def build(libs_to_build, force=False):
    # Clear old static files before a full rebuild. When only some libraries are built,
    # the files of the others must be kept; each library clears its own files anyway.
    is_full_build = len(libs_to_build) == len(get_all_libraries())
    if force and is_full_build and getattr(settings, "STATIC_ROOT", None):
        tetra_pattern = os.path.join(settings.STATIC_ROOT, "*/tetra/")
        for tetra_dir in glob.glob(tetra_pattern):
            if os.path.exists(tetra_dir):
                print(f"Clearing old static files: {tetra_dir}")
                shutil.rmtree(tetra_dir)

    print("Tetra: Building Javascript and CSS")
    print(" - Libraries: %s" % ",".join(o.display_name for o in libs_to_build))
    for lib in libs_to_build:
        lib.build(force=force)


def runserver_build():
    build(get_all_libraries())
