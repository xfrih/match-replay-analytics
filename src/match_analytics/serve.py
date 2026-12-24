"""A local static server for `web/` that answers HTTP Range requests.

`python -m http.server` always sends whole files, and browsers cannot seek in an mp4 served that
way, so the highlight clips would always restart from their first frame. GitHub Pages supports
ranges; this keeps local development the same. Single ranges only (all a <video> asks for).
"""

from __future__ import annotations

import os
import re
from functools import partial
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

RANGE = re.compile(r"bytes=(\d*)-(\d*)$")


def parse_range(header: str | None, size: int) -> tuple[int, int] | None:
    """(first, last) byte, inclusive, of a single `Range` header, clipped to the file size.
    None means "send the whole file"; an unsatisfiable range raises ValueError."""
    if not header:
        return None
    m = RANGE.match(header.strip())
    if not m or (not m.group(1) and not m.group(2)):
        return None
    if m.group(1):
        first = int(m.group(1))
        last = int(m.group(2)) if m.group(2) else size - 1
    else:  # suffix range: the last N bytes
        first, last = max(0, size - int(m.group(2))), size - 1
    last = min(last, size - 1)
    if first > last or first >= size:
        raise ValueError(header)
    return first, last


class RangeHandler(SimpleHTTPRequestHandler):
    def send_head(self):  # noqa: D401 - http.server API
        path = self.translate_path(self.path)
        if os.path.isdir(path) or not os.path.isfile(path) or "Range" not in self.headers:
            return super().send_head()
        size = os.path.getsize(path)
        try:
            span = parse_range(self.headers["Range"], size)
        except ValueError:
            self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
            self.send_header("Content-Range", f"bytes */{size}")
            self.end_headers()
            return None
        if span is None:
            return super().send_head()
        first, last = span
        fh = open(path, "rb")  # noqa: SIM115 - closed by copyfile's caller
        fh.seek(first)
        self.send_response(HTTPStatus.PARTIAL_CONTENT)
        self.send_header("Content-Type", self.guess_type(path))
        self.send_header("Content-Range", f"bytes {first}-{last}/{size}")
        self.send_header("Content-Length", str(last - first + 1))
        self.send_header("Accept-Ranges", "bytes")
        self.end_headers()
        self._remaining = last - first + 1
        return fh

    def copyfile(self, source, outputfile):
        remaining = getattr(self, "_remaining", None)
        if remaining is None:
            return super().copyfile(source, outputfile)
        self._remaining = None
        while remaining > 0:
            chunk = source.read(min(64 * 1024, remaining))
            if not chunk:
                break
            try:
                outputfile.write(chunk)
            except (ConnectionResetError, BrokenPipeError):  # the browser cancelled the range
                break
            remaining -= len(chunk)
        return None

    def end_headers(self):
        if "Range" not in self.headers:
            self.send_header("Accept-Ranges", "bytes")
        super().end_headers()


def serve(directory: Path, port: int = 8000, bind: str = "127.0.0.1") -> None:
    handler = partial(RangeHandler, directory=str(directory))
    with ThreadingHTTPServer((bind, port), handler) as httpd:
        print(f"Serving {directory} at http://{bind}:{port}/ (Ctrl+C to stop)")
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass
