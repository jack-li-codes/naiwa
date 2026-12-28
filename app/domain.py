"""Catalog, integer-cent pricing and reservation validation. No I/O side effects."""
import hashlib
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
ACTIVE = ('verified', 'reconfirmed', 'confirmed', 'flagged')
DROP_STATUSES = {
    'coming_soon': 'Coming Soon',
    'reservations_open': 'Reservations Open',
    'production_confirmed': 'Production Confirmed',
    'in_production': 'In Production',
    'ready_for_pickup': 'Ready for Pickup',
    'sold_out': 'Sold Out',
    'drop_closed': 'Drop Closed',
}


class Problem(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def load_catalog(path=None):
    catalog = json.loads(Path(path or ROOT / 'config/catalog.json').read_text())
    assert [v['id'] for v in catalog['variants']] == [f'nw-{i:02}' for i in range(15)], 'Catalog IDs/order must be nw-00 through nw-14'
    for kind in ('sticker', 'pin'):
        rule = catalog['pricing'][kind]
        assert type(rule['unitCents']) is int and rule['unitCents'] > 0
        for bundle in rule['bundles']:
            assert type(bundle['quantity']) is int and 1 < bundle['quantity'] <= 100
            assert type(bundle['cents']) is int and bundle['cents'] > 0
    for value in catalog['limits'].values():
        assert type(value) is int and 0 < value <= 10000
    for variant in catalog['variants']:
        assert re.fullmatch(r'#[0-9a-fA-F]{6}', variant['color'])
        assert type(variant['sticker']) is bool and type(variant['pin']) is bool
    assert catalog['emailDomains'] and all(re.fullmatch(r'[a-z0-9.-]+', d) for d in catalog['emailDomains'])
    assert catalog['drop']['status'] in DROP_STATUSES
    return catalog


def load_community(path=None):
    community = json.loads(Path(path or ROOT / 'config/community.json').read_text())
    instagram = community.get('instagram', {})
    discord = community.get('discord', {})
    wechat = community.get('wechat', {})
    # Configuration-only channels; never generate an invite or QR code.
    for value in (instagram.get('url', ''), discord.get('inviteUrl', '')):
        if value:
            parsed = urlsplit(value)
            if parsed.scheme != 'https' or not parsed.netloc or parsed.username or parsed.password:
                raise ValueError('Community links must be explicit HTTPS URLs without credentials')
    qr = wechat.get('qrImage', '')
    if qr and (not re.fullmatch(r'/assets/community/[a-zA-Z0-9_-]+\.(png|jpg|jpeg|webp)', qr) or not (ROOT / 'public' / qr.lstrip('/')).is_file()):
        raise ValueError('WeChat QR must name a supplied local image under public/assets/community/')
    return {'instagram': instagram, 'discord': discord, 'wechat': wechat}


def version(catalog):
    # Prices, availability, limits and pickup wording all invalidate reconfirmation.
    return hashlib.sha256(json.dumps(catalog, sort_keys=True).encode()).hexdigest()[:16]


def normalize_email(value, catalog):
    if not isinstance(value, str) or len(value) > 254:
        raise Problem('Enter a valid email address.')
    value = value.strip().lower()
    if not re.fullmatch(r'[a-z0-9][a-z0-9._-]*@[a-z0-9-]+(\.[a-z0-9-]+)+', value):
        raise Problem('Use your primary email address, without a + alias.')
    if not value.endswith("@example.test"):
        raise Problem("Use a fictional address ending in @example.test.")
    return value


def best_price(quantity, rule):
    """Unbounded bundle combinations; choose the lowest total for exact quantity."""
    dp = [(0, [])]
    options = [{'quantity': 1, 'cents': rule['unitCents']}, *rule['bundles']]
    for n in range(1, quantity + 1):
        candidates = [(dp[n-o['quantity']][0]+o['cents'], dp[n-o['quantity']][1]+[o['quantity']]) for o in options if o['quantity'] <= n]
        dp.append(min(candidates, key=lambda item: item[0]))
    cents, groups = dp[quantity]
    return {'quantity': quantity, 'cents': cents, 'groups': groups,
            'regularCents': quantity * rule['unitCents']}


def quote(items, catalog, fulfilled=None):
    if not isinstance(items, list) or not 1 <= len(items) <= 30:
        raise Problem('Choose at least one item, with at most 30 distinct product lines.')
    variants = {v['id']: v for v in catalog['variants']}
    clean, seen, counts = [], set(), {'sticker': 0, 'pin': 0}
    prior = {}
    for item in fulfilled or []:
        key = (item['variantId'], item['type'])
        prior[key] = prior.get(key, 0) + item['quantity']
    for item in items:
        if not isinstance(item, dict):
            raise Problem('Invalid product line.')
        vid, kind, quantity = item.get('variantId'), item.get('type'), item.get('quantity')
        if not isinstance(vid, str) or not isinstance(kind, str) or vid not in variants or kind not in counts:
            raise Problem('Unknown product.')
        if not variants[vid][kind]:
            raise Problem(f'{variants[vid]["name"]} {kind} is currently unavailable.')
        if type(quantity) is not int or not 1 <= quantity <= 15:
            raise Problem('Quantities must be whole numbers from 1 to 15.')
        key = (vid, kind)
        if key in seen:
            raise Problem('Duplicate product lines are not allowed.')
        seen.add(key)
        if kind == 'sticker' and quantity + prior.get(key, 0) > catalog['limits']['stickersPerVariant']:
            raise Problem('Maximum 3 stickers per variant per customer in this drop.')
        counts[kind] += quantity
        clean.append({'variantId': vid, 'type': kind, 'quantity': quantity})
    for kind, limit in [('sticker', 'stickersPerCustomer'), ('pin', 'pinsPerCustomer')]:
        if counts[kind] + sum(q for (_, k), q in prior.items() if k == kind) > catalog['limits'][limit]:
            raise Problem(f'Maximum {catalog["limits"][limit]} {kind}s per customer in this drop, including collected items.')
    breakdown = {kind: best_price(n, catalog['pricing'][kind]) for kind, n in counts.items()}
    total = sum(b['cents'] for b in breakdown.values())
    if total > catalog['limits']['unpaidCents']:
        raise Problem('Unpaid reservations cannot exceed CAD $30 after bundle savings.')
    return {'items': sorted(clean, key=lambda i: (i['variantId'], i['type'])),
            'totalCents': total, 'savingsCents': sum(b['regularCents']-b['cents'] for b in breakdown.values()),
            'breakdown': breakdown, 'version': version(catalog)}
