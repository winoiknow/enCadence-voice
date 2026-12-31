"""Stands in for the releases on GitHub: python releases.py <folder> <port>. The folder has one folder per version, such as v1.0.0."""
import re
import sys
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


class Releases(SimpleHTTPRequestHandler):
    def do_GET(self):
        versions = sorted((p.name for p in Path(self.directory).glob("v*")), key=lambda v: [int(n) for n in re.findall(r"\d+", v)])
        if self.path.endswith("/latest"):
            self.send_response(302)
            self.send_header("Location", f"http://{self.headers['Host']}/tag/{versions[-1]}")
            self.send_header("Content-Length", "0")
            return self.end_headers()
        self.path = self.path.replace("/latest/download/", f"/{versions[-1]}/").replace("/download/", "/")
        super().do_GET()


ThreadingHTTPServer(("127.0.0.1", int(sys.argv[2])), partial(Releases, directory=sys.argv[1])).serve_forever()
