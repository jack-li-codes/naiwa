import argparse
import json
import mimetypes
import os
from tempfile import TemporaryDirectory
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .domain import ROOT, DROP_STATUSES, Problem, load_catalog, version
from .service import Service, password_hash
from .i18n import language, translate


def handler_for(service, origin):
    class Handler(BaseHTTPRequestHandler):
        server_version = 'NaiwaLocal'

        def log_message(self, *args):
            # Avoid customer addresses, paths containing tokens, and credentials in logs.
            pass

        def respond(self, status, data, content_type='application/json; charset=utf-8', cookie=None, download=False):
            raw = data if isinstance(data, bytes) else (json.dumps(data, ensure_ascii=False).encode() if content_type.startswith('application/json') else data.encode())
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(raw)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('X-Frame-Options', 'DENY')
            self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
            if cookie is not None:
                self.send_header('Set-Cookie', cookie)
            if download:
                self.send_header('Content-Disposition', 'attachment; filename="naiwa-reservations.csv"')
            self.end_headers()
            self.wfile.write(raw)

        def token(self):
            jar = SimpleCookie()
            try:
                jar.load(self.headers.get('Cookie', ''))
                return jar['naiwa_demo_session'].value if 'naiwa_demo_session' in jar else None
            except Exception:
                return None

        def user(self, role=None):
            return service.session(self.token(), role)

        def cookie(self, token, role='customer'):
            return f'naiwa_demo_session={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age={3600 if role == "founder" else 86400}'

        def do_GET(self):
            self.dispatch('GET')

        def do_POST(self):
            self.dispatch('POST')

        def do_PATCH(self):
            self.dispatch('PATCH')

        def dispatch(self, method):
            try:
                if urlsplit(self.path).path == '/healthz' and method == 'GET':
                    try:service.store.healthy()
                    except Exception:return self.respond(503, {'status':'unavailable'})
                    return self.respond(200, {'status':'ok'})
                # Defend localhost against DNS rebinding; ignore forwarded headers.
                if self.headers.get('Host') != urlsplit(origin).netloc:
                    raise Problem('Invalid host.', 403)
                path = urlsplit(self.path).path
                body = {}
                if method != 'GET':
                    if self.headers.get('Origin') != origin:
                        raise Problem('Same-origin requests are required.', 403)
                    if self.headers.get('Content-Type', '').split(';')[0] != 'application/json':
                        raise Problem('JSON requests are required.', 415)
                    try:
                        length = int(self.headers.get('Content-Length', '0'))
                    except ValueError:
                        raise Problem('Invalid content length.')
                    if not 0 < length <= 16384:
                        raise Problem('Request body is too large or empty.', 413)
                    self.connection.settimeout(10)
                    try:
                        body = json.loads(self.rfile.read(length))
                    except (ValueError, UnicodeDecodeError):
                        raise Problem('Invalid JSON.')
                    if not isinstance(body, dict):
                        raise Problem('Expected a JSON object.')
                ip = self.client_address[0]
                if path.startswith('/api/'):
                    service.rate('api:' + ip, 300, 60)
                if path == '/api/catalog' and method == 'GET':
                    return self.respond(200, {**service.catalog, 'version': version(service.catalog), 'emailMode': service.mailer.channel, 'authMode':'link', 'reservationsEnabled':True,
                                             'drop': service.drop_status(), 'dropStatuses': DROP_STATUSES, 'community': service.community})
                if path == '/api/drop' and method == 'GET':
                    return self.respond(200, service.drop_status())
                if path == '/api/session' and method == 'GET':
                    user = self.user()
                    return self.respond(200, {k: user[k] for k in ('principal', 'role', 'channel')})
                if path == '/api/auth/request' and method == 'POST':
                    locale=language(body.get('language', self.headers.get('Accept-Language')))
                    result=service.request_link(body.get('email'),ip,origin,locale)
                    return self.respond(200,result)
                if path == '/api/auth/verify' and method == 'POST':
                    old = self.token()
                    token = service.verify(body.get('token'), ip)
                    service.logout(old)
                    return self.respond(200, {'ok': True}, cookie=self.cookie(token))
                if path == '/api/founder/login' and method == 'POST':
                    token = service.founder_login(body.get('password'), ip)
                    service.logout(self.token())
                    return self.respond(200, {'ok': True}, cookie=self.cookie(token, 'founder'))
                if path == '/api/logout' and method == 'POST':
                    service.logout(self.token())
                    return self.respond(200, {'ok': True}, cookie='naiwa_demo_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0')
                if path == '/api/quote' and method == 'POST':
                    user = self.user() if self.token() else None
                    return self.respond(200, service.preview(body.get('items'), user))
                if path == '/api/orders' and method == 'GET':
                    return self.respond(200, service.list_orders(self.user('customer')))
                if path == '/api/orders' and method == 'POST':
                    result=service.create(self.user('customer'), body, self.headers.get('Idempotency-Key'))
                    return self.respond(201,result)
                if path.startswith('/api/orders/') and method == 'PATCH':
                    result=service.change(self.user(), path.rsplit('/', 1)[-1], body)
                    return self.respond(200,result)
                if path == '/api/founder/dashboard' and method == 'GET':
                    return self.respond(200, service.dashboard(self.user('founder')))
                if path == '/api/founder/drop' and method == 'PATCH':
                    return self.respond(200, service.update_drop(self.user('founder'), body))
                if path == '/api/founder/export' and method == 'GET':
                    return self.respond(200, service.export(self.user('founder')), 'text/csv; charset=utf-8', download=True)
                if path.startswith('/api/'):
                    raise Problem('Endpoint not found.', 404)
                if method != 'GET':
                    raise Problem('Method not allowed.', 405)
                relative = unquote(path).lstrip('/') or 'index.html'
                public = ROOT / 'public'
                file = (public / relative).resolve()
                if not file.is_relative_to(public.resolve()) or not file.is_file() or any(part.startswith('.') for part in Path(relative).parts):
                    raise Problem('File not found.', 404)
                mime = mimetypes.guess_type(file)[0] or 'application/octet-stream'
                return self.respond(200, file.read_bytes(), mime + ('; charset=utf-8' if mime.startswith('text/') else ''))
            except Problem as error:
                self.respond(error.status, {'error': translate(str(error), self.headers.get('Accept-Language'), service.catalog)})
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception:
                self.respond(500, {'error': translate('The local server could not complete the request. Please retry.', self.headers.get('Accept-Language'))})
    return Handler


def seed_orders(service):
    """Populate a fresh temporary store with fictional pickup orders."""
    for n, (variant, kind, qty) in enumerate([('nw-01','sticker',3), ('nw-04','pin',2), ('nw-07','sticker',2)]):
        user = {'principal': f'guest{n+1}@example.test', 'role': 'customer', 'channel': 'demo'}
        body = {'version': version(service.catalog), 'items': [
            {'variantId': variant, 'type': kind, 'quantity': qty}]}
        order = service.create(user, body, f'demo-order-{n}')
        if n != 2:
            service.change(user, order['id'], {'action': 'reconfirm', 'revision': order['revision'],
                'version': body['version'], 'acceptedTotalCents': order['quote']['totalCents']})


def main():
    parser = argparse.ArgumentParser(description='Naiwa local MVP. Binds only to loopback.')
    parser.add_argument('--port', type=int, default=8765)
    args = parser.parse_args()
    os.umask(0o077)
    origin = f'http://127.0.0.1:{args.port}'
    temporary = TemporaryDirectory(prefix='naiwa-demo-')
    service = Service(load_catalog(), temporary.name, founder_hash=password_hash('demo-only'))
    seed_orders(service)
    server = ThreadingHTTPServer(('127.0.0.1', args.port), handler_for(service, origin))
    server.daemon_threads = True
    print(f'Local: {origin}\nEmail: {service.mailer.channel}. No deployment or purchases. Ctrl+C to stop.', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        temporary.cleanup()


if __name__ == '__main__':
    main()
