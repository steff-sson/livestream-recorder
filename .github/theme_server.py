"""Liefert den Theme-Stand (dist) in der CI aus, mit CORS-Kopf wie ui.weitzelnet.com.

Ohne den Kopf blockiert der Browser die Schriften, weil App und Theme verschiedene Ports haben.
Aufruf: python3 .github/theme_server.py <verzeichnis> <port>
"""

import sys
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer


class Handler(SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        super().end_headers()


ThreadingHTTPServer(("127.0.0.1", int(sys.argv[2])), partial(Handler, directory=sys.argv[1])).serve_forever()
