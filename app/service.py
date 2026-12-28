import csv
import hashlib
import hmac
import io
import json
import secrets
import time
from pathlib import Path

from .domain import ACTIVE, DROP_STATUSES, Problem, load_community, normalize_email, quote, version
from .store import Store, order_dict
from .i18n import language, translate


# Legacy NOT NULL column. Keep older deployments from expiring new orders.
NO_ORDER_EXPIRY = 253402300799  # end of year 9999 UTC


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def password_hash(password, salt=None):
    salt = salt or secrets.token_hex(16)
    return salt + ':' + hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=16384, r=8, p=1).hex()


def password_matches(password, encoded):
    if not isinstance(password, str) or len(password) > 1024 or not encoded:
        return False
    try:
        return hmac.compare_digest(password_hash(password, encoded.split(':')[0]), encoded)
    except (ValueError, TypeError):
        return False


class Mailer:
    """Simulate delivery in the requesting browser only. No network or disk."""
    channel = 'demo'

    def send(self, email, token, origin, locale="en"):
        return '#verify=' + token


class Service:
    def __init__(self, catalog, data_dir, mailer=None, clock=None, founder_hash=None, store=None):
        self.catalog = catalog
        self.store = store or Store(Path(data_dir) / 'naiwa.sqlite3')
        self.mailer = mailer or Mailer()
        self.clock = clock or (lambda: int(time.time()))
        self.founder_hash = founder_hash
        self.community = load_community()
        drop = catalog['drop']
        with self.store.transaction() as db:
            if db.execute('SELECT 1 FROM drop_settings WHERE id<>?', (drop['id'],)).fetchone():
                raise ValueError('Use a separate NAIWA_DATA_DIR for a future drop; do not mix drop histories.')
            db.execute('INSERT OR IGNORE INTO drop_settings(id,status,announcement,updated) VALUES(?,?,?,?)',
                       (drop['id'], drop['status'], drop['announcement'], self.clock()))

    def drop_in(self, db):
        row = dict(db.execute('SELECT * FROM drop_settings WHERE id=?', (self.catalog['drop']['id'],)).fetchone())
        if row['announcement_zh'] is None and row['announcement'] == self.catalog['drop']['announcement']:
            row['announcement_zh'] = self.catalog['drop'].get('announcementZh', '')
        row['announcementZh'] = row.pop('announcement_zh') or ''
        return row

    def drop_status(self):
        with self.store.transaction() as db:
            return self.drop_in(db)

    def update_drop(self, user, body):
        if user['role'] != 'founder':
            raise Problem('Founder access required.', 403)
        status, announcement = body.get('status'), body.get('announcement')
        if not isinstance(status, str) or status not in DROP_STATUSES:
            raise Problem('Choose a valid drop status.')
        if not isinstance(announcement, str) or len(announcement) > 1000:
            raise Problem('Announcements must be text of at most 1000 characters.')
        announcement_zh = body.get('announcementZh', '')
        if not isinstance(announcement_zh, str) or len(announcement_zh) > 1000:
            raise Problem('Announcements must be text of at most 1000 characters.')
        self.rate('drop-write:' + user['principal'], 30, 3600)
        with self.store.transaction() as db:
            current = self.drop_in(db)
            if type(body.get('revision')) is not int or body['revision'] != current['revision']:
                raise Problem('Drop details changed. Refresh before saving.', 409)
            db.execute('UPDATE drop_settings SET status=?,announcement=?,announcement_zh=?,revision=revision+1,updated=? WHERE id=?',
                       (status, announcement.strip(), announcement_zh.strip(), self.clock(), current['id']))
            self.audit(db, current['id'], 'drop_status:' + status, user)
            return self.drop_in(db)

    def clean(self, db):
        now = self.clock()
        for table in ('sessions', 'challenges'):
            db.execute(f'DELETE FROM {table} WHERE expires<=?', (now,))
        db.execute('DELETE FROM rates WHERE until_time<=?', (now,))

    def rate(self, key, maximum, seconds):
        key, now = digest(key), self.clock()
        with self.store.transaction() as db:
            self.clean(db)
            row = db.execute('SELECT * FROM rates WHERE key=?', (key,)).fetchone()
            if row and row['count'] >= maximum:
                raise Problem('Too many requests. Please wait before trying again.', 429)
            if row:
                db.execute('UPDATE rates SET count=count+1 WHERE key=?', (key,))
            else:
                db.execute('INSERT INTO rates VALUES(?,?,?)', (key, 1, now + seconds))

    def request_link(self, value, ip, origin, locale="en"):
        self.rate('email-ip:' + ip, 10, 900)
        email = normalize_email(value, self.catalog)
        self.rate('email:' + email, 3, 900)
        token = secrets.token_urlsafe(32)
        with self.store.transaction() as db:
            # New request invalidates older links without revealing existing customers.
            db.execute('DELETE FROM challenges WHERE email=?', (email,))
            db.execute('INSERT INTO challenges VALUES(?,?,?,?)', (digest(token), email, self.mailer.channel, self.clock() + 900))
        try:
            link = self.mailer.send(email, token, origin, locale)
        except Exception:
            with self.store.transaction() as db:
                db.execute('DELETE FROM challenges WHERE hash=?', (digest(token),))
            raise Problem('Email delivery failed. Try the demo again.', 503)
        return {'message': translate('Demo sign-in ready. No email was sent.', locale),
                'mode': 'demo', 'demoLink': link}


    def verify(self, token, ip):
        self.rate('verify:' + ip, 20, 900)
        if not isinstance(token, str) or len(token) > 200:
            raise Problem('Invalid or expired verification link.', 401)
        with self.store.transaction() as db:
            self.clean(db)
            row = db.execute('SELECT * FROM challenges WHERE hash=?', (digest(token),)).fetchone()
            if not row:
                raise Problem('Invalid or expired verification link. Request a new one.', 401)
            db.execute('DELETE FROM challenges WHERE hash=?', (digest(token),))
            return self.new_session(db, row['email'], 'customer', row['channel'])

    def new_session(self, db, principal, role, channel):
        token = secrets.token_urlsafe(32)
        db.execute('INSERT INTO sessions VALUES(?,?,?,?,?)', (digest(token), principal, role, channel, self.clock() + (3600 if role == 'founder' else 86400)))
        return token

    def founder_login(self, password, ip):
        self.rate('founder:' + ip, 5, 900)
        founder_hash = self.founder_hash
        if not founder_hash:
            raise Problem('Founder access is locked. Complete the documented founder initialization.', 503)
        if not password_matches(password, founder_hash):
            raise Problem('Incorrect password.', 401)
        with self.store.transaction() as db:
            return self.new_session(db, 'founder', 'founder', 'local')

    def session(self, token, role=None):
        if not token or len(token) > 200:
            raise Problem('Please sign in.', 401)
        with self.store.transaction() as db:
            self.clean(db)
            row = db.execute('SELECT * FROM sessions WHERE hash=?', (digest(token),)).fetchone()
            if not row:
                raise Problem('Your session expired. Please sign in again.', 401)
            if role and row['role'] != role:
                raise Problem('Access denied.', 403)
            return dict(row)

    def logout(self, token):
        with self.store.transaction() as db:
            db.execute('DELETE FROM sessions WHERE hash=?', (digest(token or ''),))

    def list_orders(self, user):
        with self.store.transaction() as db:
            self.clean(db)
            if user['role'] == 'founder':
                rows = db.execute('SELECT * FROM orders ORDER BY created DESC, id').fetchall()
            else:
                rows = db.execute('SELECT * FROM orders WHERE email=? ORDER BY created DESC, id', (user['principal'],)).fetchall()
            return [order_dict(row, version(self.catalog)) for row in rows]

    def prior_items(self, db, email):
        rows = db.execute("SELECT quote FROM orders WHERE email=? AND status='fulfilled'", (email,)).fetchall()
        return [item for row in rows for item in json.loads(row['quote'])['items']]

    def preview(self, items, user=None):
        with self.store.transaction() as db:
            return quote(items, self.catalog, self.prior_items(db, user['principal']) if user and user['role'] == 'customer' else [])

    def create(self, user, body, key):
        if user['role'] != 'customer':
            raise Problem('Customer sign-in is required.', 403)
        if not isinstance(key, str) or not 8 <= len(key) <= 100:
            raise Problem('A valid idempotency key is required.')
        self.rate('write:' + user['principal'], 60, 3600)
        fingerprint = digest(json.dumps(body, sort_keys=True))
        with self.store.transaction() as db:
            self.clean(db)
            previous = db.execute('SELECT * FROM idempotency WHERE principal=? AND key=?', (user['principal'], key)).fetchone()
            if previous:
                if previous['fingerprint'] != fingerprint:
                    raise Problem('This submission key was already used for a different request.', 409)
                return order_dict(db.execute('SELECT * FROM orders WHERE id=?', (previous['order_id'],)).fetchone(), version(self.catalog))
            if self.drop_in(db)['status'] != 'reservations_open':
                raise Problem('This drop is not currently accepting new reservations.', 409)
            if body.get('version') != version(self.catalog):
                raise Problem('Catalog terms changed. Refresh and review your cart.', 409)
            if db.execute("SELECT 1 FROM orders WHERE email=? AND status IN ('verified','reconfirmed','confirmed','flagged')", (user['principal'],)).fetchone():
                raise Problem('You already have an active reservation. Edit or cancel it in My reservation.', 409)
            priced = quote(body.get('items'), self.catalog, self.prior_items(db, user['principal']))
            order_id, now = 'NW-' + secrets.token_hex(6).upper(), self.clock()
            db.execute('INSERT INTO orders(id,email,channel,status,quote,created,updated,expires) VALUES(?,?,?,?,?,?,?,?)',
                       (order_id, user['principal'], user['channel'], 'verified', json.dumps(priced), now, now, NO_ORDER_EXPIRY))
            db.execute('INSERT INTO idempotency VALUES(?,?,?,?)', (user['principal'], key, fingerprint, order_id))
            self.audit(db, order_id, 'created', user)
            return order_dict(db.execute('SELECT * FROM orders WHERE id=?', (order_id,)).fetchone(), version(self.catalog))

    def audit(self, db, order_id, action, user):
        db.execute('INSERT INTO audit(order_id,action,actor,timestamp) VALUES(?,?,?,?)', (order_id, action, user['role'], self.clock()))

    def change(self, user, order_id, body):
        self.rate('write:' + user['principal'], 60, 3600)
        with self.store.transaction() as db:
            self.clean(db)
            row = db.execute('SELECT * FROM orders WHERE id=?', (order_id,)).fetchone()
            if not row or (user['role'] != 'founder' and row['email'] != user['principal']):
                raise Problem('Reservation not found.', 404)
            if type(body.get('revision')) is not int or row['revision'] != body['revision']:
                raise Problem('Reservation changed. Refresh before trying again.', 409)
            order = order_dict(row, version(self.catalog))
            action, status, now = body.get('action'), row['status'], self.clock()
            if status not in ACTIVE:
                raise Problem('This reservation is closed.', 409)
            next_status, priced, paid, reconfirmed = status, order['quote'], row['paid_cents'], row['reconfirmed']
            if action == 'cancel':
                next_status = 'cancelled'
            elif action in ('edit', 'reconfirm') and user['role'] == 'customer':
                drop_status = self.drop_in(db)['status']
                if action == 'edit' and (drop_status != 'reservations_open'):
                    raise Problem('Item changes are closed for this drop. You may still cancel.', 409)
                if action == 'reconfirm' and drop_status in ('coming_soon', 'drop_closed'):
                    raise Problem('Reconfirmation is not open for this drop.', 409)
                if status not in ('verified', 'reconfirmed'):
                    raise Problem('This order is locked for founder review. You can still cancel it.', 409)
                if body.get('version') != version(self.catalog):
                    raise Problem('Review the current catalog terms before continuing.', 409)
                priced = quote(body.get('items') if action == 'edit' else priced['items'], self.catalog, self.prior_items(db, row['email']))
                if action == 'reconfirm' and (type(body.get('acceptedTotalCents')) is not int or body['acceptedTotalCents'] != priced['totalCents']):
                    raise Problem('Review and accept the current total before reconfirming.', 409)
                next_status = 'verified' if action == 'edit' else 'reconfirmed'
                reconfirmed = None if action == 'edit' else now
            elif user['role'] == 'founder' and action == 'reopen':
                next_status, reconfirmed = 'verified', None
            elif user['role'] == 'founder' and action == 'flag':
                next_status, reconfirmed = 'flagged', None
            elif user['role'] == 'founder' and action == 'confirm':
                if self.drop_in(db)['status'] in ('coming_soon', 'drop_closed'):
                    raise Problem('Order confirmation is closed for this drop.', 409)
                if status != 'reconfirmed' or order['stale']:
                    raise Problem('A current customer reconfirmation is required.', 409)
                next_status = 'confirmed'
            elif user['role'] == 'founder' and action == 'fulfill':
                if self.drop_in(db)['status'] not in ('ready_for_pickup', 'sold_out'):
                    raise Problem('Set the drop to Ready for Pickup before recording handoffs.', 409)
                if status != 'confirmed' or order['stale']:
                    raise Problem('Only a confirmed order with current terms can be fulfilled.', 409)
                if type(body.get('paidCents')) is not int or body['paidCents'] != priced['totalCents'] or body.get('handoff') is not True:
                    raise Problem('Confirm handoff and the exact payment received in cents.')
                next_status, paid = 'fulfilled', body['paidCents']
            else:
                raise Problem('This transition is not allowed.', 403)
            db.execute('UPDATE orders SET status=?,quote=?,updated=?,revision=revision+1,reconfirmed=?,paid_cents=? WHERE id=?',
                       (next_status, json.dumps(priced), now, reconfirmed, paid, order_id))
            self.audit(db, order_id, action, user)
            return order_dict(db.execute('SELECT * FROM orders WHERE id=?', (order_id,)).fetchone(), version(self.catalog))

    def dashboard(self, user):
        if user['role'] != 'founder':
            raise Problem('Founder access required.', 403)
        orders = self.list_orders(user)
        valid = [o for o in orders if o['status'] in ('verified', 'reconfirmed', 'confirmed') and not o['stale']]
        reconfirmed = [o for o in valid if o['status'] in ('reconfirmed', 'confirmed')]
        real = [o for o in reconfirmed if o['channel'] == 'external']
        demand = []
        for variant in self.catalog['variants']:
            for kind in ('sticker', 'pin'):
                def units(group):
                    return sum(i['quantity'] for o in group for i in o['quote']['items'] if i['variantId'] == variant['id'] and i['type'] == kind)
                demand.append({'variantId': variant['id'], 'name': variant['name'], 'type': kind,
                               'verified': units(valid), 'reconfirmed': units(reconfirmed),
                               'recommended': units(real), 'demoRecommended': units([o for o in reconfirmed if o['channel'] == 'demo'])})
        counts = {s: sum(o['status'] == s for o in orders) for s in (*ACTIVE, 'fulfilled', 'cancelled', 'expired')}
        return {'orders': orders, 'counts': counts, 'demand': demand, 'drop': self.drop_status(),
                'projectedCents': sum(o['quote']['totalCents'] for o in valid),
                'reconfirmedCents': sum(o['quote']['totalCents'] for o in reconfirmed),
                'realReconfirmedCents': sum(o['quote']['totalCents'] for o in real),
                'collectedCents': sum(o['paid_cents'] for o in orders if o['status'] == 'fulfilled'),
                'demo': self.mailer.channel == 'demo',
                'note': 'Simulated demand excludes closed, flagged and stale reservations.'}

    def export(self, user):
        if user['role'] != 'founder':
            raise Problem('Founder access required.', 403)
        stream = io.StringIO(newline='')
        writer = csv.writer(stream)
        writer.writerow(['order_id', 'email', 'status', 'verification', 'stale', 'variant_id', 'product_type', 'quantity', 'order_total_cents', 'paid_cents', 'created_utc_epoch'])
        def safe(value):
            value = str(value)
            return "'" + value if value.lstrip().startswith(('=', '+', '-', '@')) else value
        for order in self.list_orders(user):
            for index, item in enumerate(order['quote']['items']):
                writer.writerow(map(safe, [order['id'], order['email'], order['status'], order['channel'], order['stale'], item['variantId'], item['type'], item['quantity'], order['quote']['totalCents'] if index == 0 else '', order['paid_cents'] if index == 0 else '', order['created']]))
        return '\ufeff' + stream.getvalue()
