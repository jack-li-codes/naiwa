# Naiwa 奶蛙

A bilingual storefront for reserving collectible stickers and pins. Shoppers can mix designs for bundle pricing, revise an order and confirm the final total. The founder dashboard tracks demand and records pickup.

[Jack Li](https://github.com/jack-li-codes) · Python · SQLite · JavaScript · English and Simplified Chinese

<table>
<tr>
<td width="75%"><img src="docs/catalog.png" alt="English storefront showing sticker and pin pairs from the Pond Club sample collection"></td>
<td width="25%"><img src="docs/mobile.png" alt="Mobile product detail in Chinese with sticker and pin quantity selectors"></td>
</tr>
</table>

**Local portfolio demo.** The 15 illustrations and three starting reservations are demo fixtures. There is no connection to the live store, payment processing or email delivery. The demo shows a simulated sign-in link directly in the browser. Anyone with local access can use the sample accounts.

[Run the demo](#run-the-demo) · [Pricing algorithm](app/domain.py) · [Reservation logic](app/service.py) · [Test suite](tests)

## Run the demo

Use Python 3.11 or newer with OpenSSL-backed `hashlib.scrypt`. No package installation, accounts or environment files are needed.

```sh
python3 -m app.server
```

Open [127.0.0.1:8765](http://127.0.0.1:8765/). The server listens on loopback only. Keep it local and use fictional data. Stopping the server normally clears the temporary database. A saved bag and language preference can remain in the browser.

### Try one reservation

1. Open **Mint** and add three stickers. The bag should show **$5 CAD**, a $1 saving.
2. In **My reservation**, leave `guest@example.test` in the field. Select **Create demo link**, then **Open simulated sign-in link**. Only addresses ending in `@example.test` are accepted.
3. Select **Reserve for free** and reconfirm the order. Editing an order requires a new confirmation.
4. Open the [founder dashboard](http://127.0.0.1:8765/founder.html) in another browser profile or private window. Use the public demo password `demo-only`. This is a simulated role switch.
5. Confirm the guest’s order. Change the drop status to **Ready for Pickup** and save. Select **Record pickup**, enter `5.00` and confirm the simulated handoff.

![Founder dashboard showing a fulfilled fictional order and five dollars in simulated receipts](docs/pickup.png)

## Design decisions

### Finding the cheapest bundle combination

Consider six stickers at $3 each, with a three-pack for $5 and a four-pack for $7. Taking the largest pack first costs $13 after adding two singles. Two three-packs cost $10.

The [pricing function](app/domain.py) computes the minimum cost for every quantity up to the requested count. For each possible last pack, it adds the pack price to the best cost for the remaining quantity. It keeps the winning combination as well as the total in integer cents. The [independent test](tests/test_demo.py) checks 735 synthetic pricing cases against exhaustive enumeration.

### Handling two submissions at once

The [service](app/service.py) records an order and its idempotency key in one [SQLite transaction](app/store.py). Repeating the same request returns the existing order. Changing the request while reusing the key produces a conflict. A partial unique index enforces one active reservation per address even when submissions use different keys.

### Keeping a confirmed total valid

A price or availability change can make a previously accepted order stale. The server checks the catalog version, the order revision and the accepted total before applying changes. Marking a drop ready for pickup never records a payment by itself.

## Verification

```sh
python3 -m unittest discover -s tests
node --test tests/i18n.test.mjs
```

The Python tests use temporary databases and local HTTP servers. The JavaScript tests use Node.js 20 or newer. Coverage includes simultaneous reservations, stale quotes, pickup rules, role separation, simulated sign-in and bilingual UI behavior.
