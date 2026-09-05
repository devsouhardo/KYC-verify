#!/usr/bin/env python3
"""Serve frontend/dist with the SPA fallback production already has.

firebase.json rewrites `**` -> /index.html; `python3 -m http.server` 404s
instead, so /s/<token> and /dashboard/sessions/<id> worked in prod and nowhere
else — the reason e2e/lib/session.ts entered every spec at /index.html and
App.tsx's catch-all route was exercised by nothing.

Same CLI as the thing it replaces: `spa-server.py PORT -d DIR`.
"""

import argparse
import os
from functools import partial
from http.server import SimpleHTTPRequestHandler, test


class SPAHandler(SimpleHTTPRequestHandler):
    def send_head(self):
        # Anything not on disk becomes index.html — including a missing
        # /assets/*.js, which is what Hosting's `**` rewrite does too. Matching
        # prod is the point: a fallback that 404s assets would make the local
        # GUI fail on cases production serves.
        if not os.path.exists(self.translate_path(self.path)):
            self.path = "/index.html"
        return super().send_head()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("port", type=int)
    ap.add_argument("-d", "--directory", default=".")
    # Loopback by default, unlike `python3 -m http.server`, which binds 0.0.0.0.
    # The shared box serves tuiber.com production and CLAUDE.md forbids binding
    # a public port there; nothing needs more than loopback anyway — the tunnel
    # ssh -L's to localhost, and Playwright runs on the box itself.
    ap.add_argument("--bind", default="127.0.0.1")
    args = ap.parse_args()
    test(partial(SPAHandler, directory=args.directory), port=args.port, bind=args.bind)
