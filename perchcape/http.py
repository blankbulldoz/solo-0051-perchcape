from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from urllib.parse import urlsplit

from .api import PREFIX
from .canonical import encode
from .errors import InputError, IntegrityError, MethodNotAllowed, MissingError


ASSETS = Path(__file__).parent / 'web'
STATIC = {'/': ('index.html', 'text/html'), '/style.css': ('style.css', 'text/css'),
          '/app.js': ('app.js', 'text/javascript'), '/render.js': ('render.js', 'text/javascript')}
READONLY_STATIC = {'/': ('readonly.html', 'text/html'), '/style.css': ('style.css', 'text/css'),
                   '/render.js': ('render.js', 'text/javascript'),
                   '/readonly.js': ('readonly.js', 'text/javascript')}
MAX_BODY = 2 * 1024 * 1024
STATUS = {InputError: HTTPStatus.BAD_REQUEST, MissingError: HTTPStatus.NOT_FOUND,
          IntegrityError: HTTPStatus.CONFLICT, MethodNotAllowed: HTTPStatus.METHOD_NOT_ALLOWED}


class Handler(BaseHTTPRequestHandler):
    def respond(self, code, body, mime='application/json', download=None):
        self.send_response(code)
        self.send_header('Content-Type', f'{mime}; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', "default-src 'self'; frame-ancestors 'none'; form-action 'self'")
        self.send_header('Cache-Control', 'no-store')
        if download:
            self.send_header('Content-Disposition', f'attachment; filename="{download}"')
        self.end_headers()
        self.wfile.write(body)

    def content(self):
        length = self.headers.get('Content-Length', '')
        if not length.isascii() or not length.isdecimal() or len(length) > 8 or not 0 < int(length) <= MAX_BODY:
            raise InputError('请输入不超过 2 MiB 的 JSON')
        try:
            return json.loads(self.rfile.read(int(length)))
        except (ValueError, UnicodeError) as exc:
            raise InputError('JSON 无法解析') from exc

    def handle_request(self):
        path = urlsplit(self.path).path
        try:
            if self.command == 'GET' and path in self.server.static:
                name, mime = self.server.static[path]
                return self.respond(HTTPStatus.OK, (ASSETS / name).read_bytes(), mime)
            if not path.startswith(PREFIX):
                raise MissingError('页面不存在')
            route = path[len(PREFIX):]
            payload = self.content() if self.command == 'POST' else None
            result = self.server.api.route(self.command, route, payload)
            download = None
            if route.endswith('/bundle') and 'evidence' in result:
                download = f'perchcape-{result["evidence"]["id"][:12]}.json'
            elif route.endswith('/evidence') and 'evidence' in result:
                download = f'perchcape-compliance-{result["evidence"]["id"][:12]}.json'
            elif route == 'evidence':
                download = f'perchcape-compliance-{str(result.get("release", ""))[:12]}.json'
            self.respond(HTTPStatus.OK, encode(result), download=download)
        except (InputError, MissingError, IntegrityError, MethodNotAllowed) as exc:
            self.respond(STATUS[type(exc)], encode({'error': str(exc)}))

    do_GET = do_POST = handle_request


def server(host, port, api, static=None):
    result = ThreadingHTTPServer((host, port), Handler)
    result.api = api
    result.static = STATIC if static is None else static
    return result
