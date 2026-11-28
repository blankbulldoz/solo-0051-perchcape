from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from urllib.parse import urlsplit

from .api import PREFIX
from .canonical import encode
from .errors import InputError, IntegrityError, MissingError, RangeError


ASSETS = Path(__file__).parent / 'web'
STATIC = {'/': ('index.html', 'text/html'), '/style.css': ('style.css', 'text/css'),
          '/app.js': ('app.js', 'text/javascript'), '/render.js': ('render.js', 'text/javascript')}
MAX_BODY = 2 * 1024 * 1024
ZIP_MIME = 'application/zip'


class Handler(BaseHTTPRequestHandler):
    def respond(self, code, body, mime='application/json', download=None, extra=None):
        self.send_response(code)
        self.send_header('Content-Type', f'{mime}; charset=utf-8' if mime.endswith('json')
                         or mime.startswith('text') else mime)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', "default-src 'self'; frame-ancestors 'none'; form-action 'self'")
        self.send_header('Cache-Control', 'no-store')
        if download:
            self.send_header('Content-Disposition', f'attachment; filename="{download}"')
        if extra:
            for name, value in extra:
                self.send_header(name, value)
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
            if self.command == 'GET' and path in STATIC:
                name, mime = STATIC[path]
                return self.respond(HTTPStatus.OK, (ASSETS / name).read_bytes(), mime)
            if not path.startswith(PREFIX):
                raise MissingError('页面不存在')
            route = path[len(PREFIX):]
            payload = self.content() if self.command == 'POST' else None
            result = self.server.api.route(self.command, route, payload)
            if isinstance(result, tuple) and result and result[0] == 'package':
                return self.send_package(route, result[1])
            download = None
            if route.endswith('/bundle'):
                download = f'perchcape-{result["evidence"]["id"][:12]}.json'
            self.respond(HTTPStatus.OK, encode(result), download=download)
        except (InputError, MissingError, IntegrityError, RangeError) as exc:
            status = {InputError: HTTPStatus.BAD_REQUEST, MissingError: HTTPStatus.NOT_FOUND,
                      IntegrityError: HTTPStatus.CONFLICT, RangeError: HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE}
            self.respond(status[type(exc)], encode({'error': str(exc)}),
                         extra=[('Content-Range', 'bytes */*')] if isinstance(exc, RangeError) else None)

    def send_package(self, route, identity):
        handovers = self.server.api.handovers
        status, blob, span = handovers.slice(identity, self.headers.get('Range'))
        name = f'perchcape-handover-{identity[:12]}.zip'
        extra = [('Accept-Ranges', 'bytes')]
        if span is None:
            return self.respond(HTTPStatus.OK, blob, ZIP_MIME, download=name, extra=extra)
        start, end, total = span
        extra.append(('Content-Range', f'bytes {start}-{end}/{total}'))
        self.respond(status, blob, ZIP_MIME, download=name, extra=extra)

    do_GET = do_POST = handle_request


def server(host, port, api):
    result = ThreadingHTTPServer((host, port), Handler)
    result.api = api
    return result
