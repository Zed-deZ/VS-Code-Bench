"""Cross-run, cross-process family limits. Waiting for a slot is not a sent request."""
import contextlib
import fcntl
import time


@contextlib.contextmanager
def slot(root, family, limit):
    folder = root / family
    folder.mkdir(parents=True, exist_ok=True)
    handle = None
    while handle is None:
        for index in range(limit):
            candidate = (folder / str(index)).open('a+')
            try:
                fcntl.flock(candidate, fcntl.LOCK_EX | fcntl.LOCK_NB)
                handle = candidate
                break
            except BlockingIOError:
                candidate.close()
        if handle is None:
            time.sleep(.2)
    try:
        yield
    finally:
        handle.close()
