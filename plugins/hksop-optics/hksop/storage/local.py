"""Host-owned paths. Never derive a directory or file name from a tool request."""

import os
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile


def home():
    path = Path(os.environ.get("HKSOP_HOME", Path.home() / ".hksop-optics"))
    if not path.is_absolute():
        raise ValueError("HKSOP_HOME must be absolute")
    return path


def replace(path, text):
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as f:
        staged = Path(f.name)
        try:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            f.close()
            staged.unlink(missing_ok=True)
            raise
    try:
        os.replace(staged, path)
    finally:
        staged.unlink(missing_ok=True)


@contextmanager
def exclusive():
    root = home()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    # The OS releases this advisory lock even if the process is killed.
    with (root / ".lock").open("a+b") as handle:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX)
        yield root
