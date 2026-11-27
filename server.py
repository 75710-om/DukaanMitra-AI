"""Run the DukaanMitra AI web app with the Python standard library."""

import argparse
import json
import mimetypes
import os
import re
import sqlite3
from contextlib import closing
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

import parser
import store


ROOT = Path(__file__).resolve().parent
PUBLIC = ROOT / 'public'
COOKIE = 'dukaanmitra_session'
MAX_BODY = 16_384
EDIT_PATH = re.compile(r'/api/transactions/([1-9][0-9]{0,18})/(edit|undo)')
POST_PATHS = {'/api/register', '/api/login', '/api/demo', '/api/demo/reset', '/api/logout',
              '/api/interpret', '/api/transactions', '/api/cancel'}
LANGUAGES = {'en': 'en', 'en-in': 'en', 'hi': 'hi', 'hi-in': 'hi', 'hinglish': 'hinglish'}
QUERIES = {'sales', 'summary', 'credit', 'stock', 'expenses', 'profit', 'recommendations'}
ASSET_TYPES = {'.js': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8',
               '.html': 'text/html; charset=utf-8', '.svg': 'image/svg+xml'}


class AppServer(ThreadingHTTPServer):
    def __init__(self, address, database, secure_cookie, public_origin):
        super().__init__(address, Handler)
        self.database = database
        self.secure_cookie = secure_cookie
        self.allowed_origins = {f'http://{host}:{self.server_port}' for host in ('localhost', '127.0.0.1')}
        if address[0] not in ('localhost', '127.0.0.1', '0.0.0.0'):
            self.allowed_origins.add(f'http://{address[0]}:{self.server_port}')
        if public_origin:
            self.allowed_origins.add(public_origin)
        if self.server_port == 80:
            self.allowed_origins.update({'http://localhost', 'http://127.0.0.1'})
        self.allowed_hosts = {urlsplit(origin).netloc for origin in self.allowed_origins}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.handle_get()

    def do_HEAD(self):
        self.handle_get()

    def handle_get(self):
        try:
            self.check_request()
            route = self.route()
            if route == '/api/state':
                with closing(store.connect(self.server.database)) as database:
                    self.send_json(store.shop_state(database, store.current_user(database, self.cookie_token())))
            elif route.startswith('/api/'):
                raise store.AppError('This endpoint could not be found.', 'not_found', 404)
            else:
                self.send_asset(route)
        except store.AppError as error:
            self.send_error_json(error)
        except sqlite3.Error as error:
            self.log_error('Database error: %s', error)
            self.send_error_json(store.AppError('The shop database could not be opened.', 'database_error', 500))

    def do_POST(self):
        try:
            self.check_request()
            route = self.route()
            if route not in POST_PATHS and not EDIT_PATH.fullmatch(route):
                raise store.AppError('This endpoint could not be found.', 'not_found', 404)
            fields = self.read_json()
            with closing(store.connect(self.server.database)) as database:
                self.post(database, route, fields)
        except store.AppError as error:
            self.send_error_json(error)
        except sqlite3.Error as error:
            self.log_error('Database error: %s', error)
            self.send_error_json(store.AppError('The shop database could not save the change.', 'database_error', 500))

    def route(self):
        # An origin web server only accepts local paths in the request target.
        if not self.path.startswith('/') or self.path.startswith('//'):
            raise store.AppError('This page could not be found.', 'not_found', 404)
        return urlsplit(self.path).path

    def check_request(self):
        host = self.headers.get('Host', '').lower()
        if host not in self.server.allowed_hosts:
            raise store.AppError('Open DukaanMitra using its configured address.', 'origin_invalid', 403)
        if self.command != 'POST':
            return
        origin = self.headers.get('Origin')
        fetch_site = self.headers.get('Sec-Fetch-Site')
        if fetch_site in ('cross-site', 'same-site') or (origin and (
                origin not in self.server.allowed_origins or urlsplit(origin).netloc != host)):
            raise store.AppError('Open DukaanMitra using its configured address.', 'origin_invalid', 403)

    def cookie_token(self):
        try:
            cookies = SimpleCookie(self.headers.get('Cookie', ''))
        except CookieError:
            return None
        token = cookies.get(COOKIE)
        return token.value if token and re.fullmatch(r'[A-Za-z0-9_-]{43}', token.value) else None

    def session_cookie(self, token):
        value = token or ''
        max_age = store.SESSION_SECONDS if token else 0
        secure = '; Secure' if self.server.secure_cookie else ''
        return f'{COOKIE}={value}; Path=/; Max-Age={max_age}; HttpOnly; SameSite=Strict{secure}'

    def read_json(self):
        length = self.headers.get('Content-Length', '0')
        if not length.isdecimal() or len(length) > 8:
            raise store.AppError('Invalid request size.')
        size = int(length)
        if size > MAX_BODY:
            raise store.AppError('That request is too large.', 'invalid_input', 413)
        if size == 0:
            return {}
        if self.headers.get_content_type() != 'application/json':
            raise store.AppError('Send the request as JSON.', 'invalid_input', 415)
        try:
            fields = json.loads(self.rfile.read(size))
        except (UnicodeError, ValueError, RecursionError):
            raise store.AppError('The request could not be read.') from None
        if not isinstance(fields, dict):
            raise store.AppError('The request could not be read.')
        return fields

    def post(self, database, route, fields):
        token = self.cookie_token()
        if route == '/api/register':
            self.send_auth_state(database, store.sign_up(database, fields, token))
            return
        if route == '/api/login':
            self.send_auth_state(database, store.sign_in(database, fields, token))
            return
        if route == '/api/demo':
            self.send_auth_state(database, store.start_demo(database, token))
            return
        if route == '/api/demo/reset':
            if fields.get('confirm') is not True:
                raise store.AppError('Confirm the demo reset first.')
            self.send_auth_state(database, store.start_demo(database, token, reset=True))
            return
        if route == '/api/logout':
            store.end_session(database, token)
            self.send_auth_state(database, None)
            return
        user = store.current_user(database, token)
        if user is None:
            raise store.AppError('Sign in or start a demo to continue.', 'auth_required', 401)
        if route == '/api/interpret':
            self.send_json(self.interpret(database, user, token, fields))
            return
        if route == '/api/cancel':
            store.cancel_confirmation(database, token, fields.get('confirmation_id'))
            self.send_json({'ok': True})
            return
        if route == '/api/transactions':
            store.commit_confirmation(database, user, token, fields.get('confirmation_id'))
        else:
            record_id, action = EDIT_PATH.fullmatch(route).groups()
            store.change_transaction(database, user, token, int(record_id), action, fields)
        self.send_json(store.shop_state(database, user))

    def send_auth_state(self, database, token):
        user = store.current_user(database, token)
        self.send_json(store.shop_state(database, user), cookie=self.session_cookie(token))

    def interpret(self, database, user, token, fields):
        command = fields.get('text')
        if (not isinstance(command, str) or not command.strip() or len(command) > 500
                or any(map(store.is_surrogate, command))):
            raise store.AppError('Enter a command using up to 500 characters.')
        language = fields.get('language', 'en')
        language = LANGUAGES.get(language.casefold(), 'en') if isinstance(language, str) else 'en'
        state = store.shop_state(database, user)
        try:
            interpretation = parser.interpret(command.strip(), language, state['products'])
        except ValueError as error:
            raise store.AppError(str(error), 'unrecognized_command') from None
        if interpretation.get('type') == 'transaction':
            proposal, confirmation_id = store.save_confirmation(database, user, token, interpretation.get('proposal'))
            return {'type': 'transaction', 'proposal': proposal, 'confirmation_id': confirmation_id}
        query = interpretation.get('query')
        if interpretation.get('type') != 'query' or not isinstance(query, str) or query not in QUERIES:
            raise store.AppError('Try a command for sales, stock, expenses or customer credit.', 'unrecognized_command')
        response = {'type': 'query', 'query': query, 'state': state}
        customer = store.description(interpretation.get('customer'), 'the customer name', 80)
        if customer:
            response['customer'] = store.normalize_customer(customer, user)
        return response

    def send_asset(self, route):
        relative = unquote(route).removeprefix('/') or 'index.html'
        if '\\' in relative or '\0' in relative or any(part.startswith('.') for part in relative.split('/')):
            raise store.AppError('This page could not be found.', 'not_found', 404)
        asset = (PUBLIC / relative).resolve()
        if not asset.is_relative_to(PUBLIC.resolve()) or not asset.is_file():
            raise store.AppError('This page could not be found.', 'not_found', 404)
        media_type = ASSET_TYPES.get(asset.suffix.lower()) or mimetypes.guess_type(asset)[0] or 'application/octet-stream'
        self.send_bytes(200, media_type, asset.read_bytes())

    def send_error_json(self, error):
        self.send_json({'error': str(error), 'code': error.code}, status=error.status)

    def send_json(self, payload, status=200, cookie=None):
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        self.send_bytes(status, 'application/json; charset=utf-8', body, cookie)

    def send_bytes(self, status, media_type, body, cookie=None):
        self.send_response(status)
        self.send_header('Content-Type', media_type)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy', "default-src 'self'; base-uri 'none'; object-src 'none'; "
                         "frame-ancestors 'none'; form-action 'self'; img-src 'self' data:; "
                         "style-src 'self'")
        if cookie is not None:
            self.send_header('Set-Cookie', cookie)
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)


def main():
    arguments = argparse.ArgumentParser(description=__doc__)
    arguments.add_argument('--host', default='127.0.0.1', help='IP address to listen on')
    arguments.add_argument('--port', type=int, default=8000, help='port to listen on')
    arguments.add_argument('--db', default=os.environ.get('DUKAANMITRA_DB', ROOT / 'data' / 'dukaanmitra.sqlite3'),
                           type=Path, help='SQLite database file')
    arguments.add_argument('--public-origin', help='allowed HTTPS origin when using a reverse proxy')
    arguments.add_argument('--secure-cookie', action='store_true', help='send session cookies over HTTPS only')
    config = arguments.parse_args()
    if config.public_origin:
        config.public_origin = config.public_origin.rstrip('/').lower()
        origin = urlsplit(config.public_origin)
        if origin.scheme not in ('http', 'https') or not origin.hostname or origin.path or origin.query or origin.fragment:
            arguments.error('--public-origin must be an HTTP or HTTPS origin with no path')
        if origin.username is not None or origin.password is not None:
            arguments.error('--public-origin cannot include credentials')
    secure_cookie = config.secure_cookie or bool(config.public_origin and config.public_origin.startswith('https://'))
    config.db = config.db.resolve()
    config.db.parent.mkdir(parents=True, exist_ok=True)
    store.initialize(config.db)
    with AppServer((config.host, config.port), config.db, secure_cookie, config.public_origin) as server:
        display_host = '127.0.0.1' if config.host == '0.0.0.0' else config.host
        print(f'DukaanMitra AI is running at http://{display_host}:{server.server_port}', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print('\nDukaanMitra stopped.')


if __name__ == '__main__':
    main()
