"""
Tiny static file server for the frontend, so you don't need a separate web
server for local use/testing. In production, serve the frontend folder from
Nginx/Caddy instead (see README).
"""
import http.server
import socketserver
import os

FRONTEND_DIR = os.path.join(os.path.dirname(__file__), "..", "frontend")
PORT = 8080


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=FRONTEND_DIR, **kwargs)


if __name__ == "__main__":
    with socketserver.TCPServer(("0.0.0.0", PORT), Handler) as httpd:
        print(f"Frontend serving at http://localhost:{PORT}")
        httpd.serve_forever()
