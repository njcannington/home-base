"""Kroger's public developer API: product prices and sales at one store.

    kroger = Kroger.from_env()          # KROGER_CLIENT_ID, KROGER_CLIENT_SECRET, KROGER_LOCATION_ID
    kroger.search("chicken thighs")     # products with this store's prices
    kroger.sales(["chicken thighs", "ground beef"])   # just the ones on sale

Kroger has no "weekly ad" call. A product is on sale at a store when its
`promo` price is below its `regular` price there, so `sales` searches a list
of everyday dinner items (groceries.toml `sale_terms`) and keeps the ones
marked down. Prices are per store, which is why the store id is required.

The app signs in as itself (client credentials, scope product.compact),
which can read products and stores but can't touch anyone's cart or account.

From the repo root, to find your store id and try your keys:

    .venv/bin/python -m app.kroger stores 31324      # stores near a ZIP code
    .venv/bin/python -m app.kroger sales             # this week's sales at your store
    .venv/bin/python -m app.kroger price "salmon"    # one item's prices
"""

import argparse
import os
import time

import httpx

API = "https://api.kroger.com/v1"
SEARCH_LIMIT = 50      # most products Kroger returns per search


class NotSetUp(Exception):
    """Kroger keys or the store id are missing. The text says what to set."""


class KrogerError(Exception):
    """Kroger answered with an error, or didn't answer."""


class Kroger:
    def __init__(self, client_id, client_secret, location_id, http=None):
        self.client_id = client_id
        self.client_secret = client_secret
        self.location_id = location_id
        self.http = http or httpx.Client(timeout=15)
        self._token = None
        self._expires = 0

    @classmethod
    def from_env(cls, env=None, http=None):
        env = os.environ if env is None else env
        client_id = env.get("KROGER_CLIENT_ID", "").strip()
        secret = env.get("KROGER_CLIENT_SECRET", "").strip()
        if not client_id or not secret:
            raise NotSetUp("Kroger isn't set up yet: KROGER_CLIENT_ID and KROGER_CLIENT_SECRET "
                           "go in .env (see docs/setup.md).")
        return cls(client_id, secret, env.get("KROGER_LOCATION_ID", "").strip(), http)

    # --- calls -------------------------------------------------------------------

    def search(self, term, limit=SEARCH_LIMIT):
        """Products matching `term`, with this store's prices."""
        if not self.location_id:
            raise NotSetUp("No Kroger store picked yet: set KROGER_LOCATION_ID in .env "
                           "(find it with `python -m app.kroger stores <ZIP>`).")
        data = self._get("/products", {"filter.term": term, "filter.locationId": self.location_id,
                                       "filter.limit": min(limit, SEARCH_LIMIT)})
        return [product(p, term) for p in data.get("data", [])]

    def sales(self, terms):
        """Everything marked down among the products for each term, biggest
        discount first, each product once."""
        found = {}
        for term in terms:
            for item in self.search(term):
                if item["on_sale"] and item["product_id"] not in found:
                    found[item["product_id"]] = item
        return sorted(found.values(), key=lambda i: (-i["percent_off"], i["name"]))

    def stores(self, zip_code, limit=5):
        data = self._get("/locations", {"filter.zipCode.near": zip_code, "filter.limit": limit})
        return [location(s) for s in data.get("data", [])]

    # --- plumbing ----------------------------------------------------------------

    def _get(self, path, params):
        for attempt in (1, 2):
            response = self._send("GET", API + path, params=params,
                                  headers={"Authorization": f"Bearer {self.token()}",
                                           "Accept": "application/json"})
            if response.status_code == 401 and attempt == 1:
                self._token = None  # token expired early: get a new one and try once more
                continue
            if response.status_code >= 400:
                raise KrogerError(f"Kroger said {response.status_code}: {response.text[:200]}")
            return response.json()

    def token(self):
        if self._token and time.time() < self._expires:
            return self._token
        response = self._send(
            "POST", API + "/connect/oauth2/token",
            data={"grant_type": "client_credentials", "scope": "product.compact"},
            auth=(self.client_id, self.client_secret))
        if response.status_code >= 400:
            raise KrogerError(f"Kroger turned down the keys ({response.status_code}). "
                              "Check KROGER_CLIENT_ID and KROGER_CLIENT_SECRET.")
        body = response.json()
        self._token = body["access_token"]
        self._expires = time.time() + int(body.get("expires_in", 1800)) - 60
        return self._token

    def _send(self, method, url, **kwargs):
        try:
            return self.http.request(method, url, **kwargs)
        except httpx.HTTPError as err:
            raise KrogerError(f"Couldn't reach Kroger: {err}") from err


def product(raw, term=""):
    """One product from Kroger's answer, cut down to what the agent needs."""
    item = (raw.get("items") or [{}])[0]
    price = item.get("price") or {}
    regular = float(price.get("regular") or 0)
    promo = float(price.get("promo") or 0)
    on_sale = 0 < promo < regular
    return {
        "product_id": raw.get("productId", ""),
        "name": raw.get("description", ""),
        "brand": raw.get("brand", ""),
        "size": item.get("size", ""),
        "category": (raw.get("categories") or [""])[0],
        "regular": regular or None,
        "price": promo if on_sale else (regular or None),
        "on_sale": on_sale,
        "percent_off": round(100 * (regular - promo) / regular) if on_sale else 0,
        "term": term,
    }


def location(raw):
    address = raw.get("address") or {}
    return {
        "location_id": raw.get("locationId", ""),
        "name": raw.get("name", ""),
        "address": ", ".join(x for x in (address.get("addressLine1"), address.get("city"),
                                         address.get("state")) if x),
    }


def main():
    parser = argparse.ArgumentParser(description="Try the Kroger keys and find your store.")
    sub = parser.add_subparsers(dest="command", required=True)
    stores = sub.add_parser("stores", help="Kroger stores near a ZIP code, with their ids")
    stores.add_argument("zip_code")
    sub.add_parser("sales", help="what's on sale this week at KROGER_LOCATION_ID")
    price = sub.add_parser("price", help="one item's prices at KROGER_LOCATION_ID")
    price.add_argument("item")
    args = parser.parse_args()

    from . import config, meals

    config.load_env()
    try:
        kroger = Kroger.from_env()
        if args.command == "stores":
            for s in kroger.stores(args.zip_code):
                print(f"{s['location_id']}  {s['name']}  ({s['address']})")
        elif args.command == "sales":
            for i in kroger.sales(meals.load_settings()["sale_terms"]):
                print(f"{i['percent_off']:>3}% off  ${i['price']:.2f} (was ${i['regular']:.2f})  "
                      f"{i['name']} {i['size']}")
        else:
            for i in kroger.search(args.item, limit=10):
                sale = f"  sale, was ${i['regular']:.2f}" if i["on_sale"] else ""
                cost = f"${i['price']:.2f}" if i["price"] else "no price"
                print(f"{cost:>8}{sale}  {i['name']} {i['size']}")
    except (NotSetUp, KrogerError) as err:
        raise SystemExit(str(err))


if __name__ == "__main__":
    main()
