"""Seek over public HTTP range-enabled ZIP archives without fetching all bytes."""
import io
import re
import time
from urllib.request import Request, urlopen

class RemoteZip(io.RawIOBase):
    def __init__(self, url):
        self.url = url
        self.pos = 0
        with self._request(0, 0) as response:
            match = re.fullmatch(r"bytes 0-0/(\d+)", response.headers.get("Content-Range", ""))
            if not match:
                raise OSError(f"Missing archive length: {url}")
            self.size = int(match[1])

    def _request(self, start, end):
        request = Request(self.url, headers={
            "Range": f"bytes={start}-{end}", "User-Agent": "cv-coding-bench/1.0",
        })
        response = urlopen(request, timeout=35)
        if response.status != 206:
            response.close()
            raise OSError(f"Expected HTTP 206 for {self.url}, got {response.status}")
        return response

    def seekable(self):
        return True

    def readable(self):
        return True

    def tell(self):
        return self.pos

    def seek(self, offset, whence=io.SEEK_SET):
        start = {io.SEEK_SET: 0, io.SEEK_CUR: self.pos, io.SEEK_END: self.size}[whence]
        self.pos = start + offset
        if self.pos < 0:
            raise OSError("Negative ZIP seek")
        return self.pos

    def read(self, size=-1):
        size = min(size, self.size - self.pos) if size >= 0 else self.size - self.pos
        if size <= 0:
            return b""
        last_error = None
        for delay in (0, 1, 3):
            time.sleep(delay)
            try:
                end = self.pos + size - 1
                with self._request(self.pos, end) as response:
                    if response.headers.get("Content-Range") != f"bytes {self.pos}-{end}/{self.size}":
                        raise OSError("Remote ZIP returned the wrong range")
                    data = response.read(size + 1)
                if len(data) != size:
                    raise OSError("Truncated ZIP range")
                self.pos += size
                return data
            except (OSError, ValueError) as exc:
                last_error = exc
        raise OSError(f"Failed ZIP range at {self.pos}: {self.url}") from last_error
