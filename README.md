# Shopping list optimiser (v1)

A household shopping list for the household. Items come in by voice ("Hey Google, add cordial to the
shopping list") through Google Keep. The page tells whoever is shopping at Coles or Woolworths what
to buy now, and holds back stock-up items that are likely to go on sale before they are needed.
The approved intent brief is `plans/shopping-optimiser-v1/intent.mdx`; the evidence behind the sale
rules is in `research/`.

**Open it:** <http://shopping.tv.home> (home network only), or <http://127.0.0.1:8788 (loopback only)>.

## What the page shows

- **Shopping at Coles / Woolworths**, in three groups. Tick an item (✓) as it goes in the bag and
  it leaves the list. Tap the ✓ again straight away to undo, or put it back from "Recently done"
  on the main page.
  - **Needed:** buy-now items; can-wait items within a week of their deadline; can-wait items that
    rarely go on sale, so there is no point waiting; items not matched yet.
  - **Worth grabbing:** can-wait items on special at this store now (30% or more below the usual price).
  - **Holding:** can-wait items kept back, each saying why: on special at the other store now, or
    likely on sale before they're due.
- **Delivery:** pick a date. The app picks the cheaper store (comparing the items both stores
  have), and lists Needed and Worth grabbing items as they will stand on that date. Add them to
  the trolley yourself, untick anything you couldn't get, then tap **Ordered** and the ticked
  items leave the list. You can switch to the other store with one tap. Nothing is ever ordered
  or paid for by the app.
- **Other shops:** pharmacy, vet and pet-store items, grouped by where, with a tick like the other
  pages. Items set up with `where:` land here, and so does anything moved with **Not a supermarket
  thing** on the Coles or Woolworths page. The app remembers that name (in its database, never in
  `setup.yaml`), so the same item lands here next time, from Keep too. **Back to supermarket** undoes it.
- **An item's page** (tap an item's name or product on the main list, the Coles, Woolworths or delivery page, or `/items`):
  - **Today's pick** at each store.
  - **Wrong product? Find the right one:** searches both stores' whole range (the hotprices files the
    app already downloads). **Add** puts a product alongside the listed ones; **Use only this** adds it
    and leaves out everything else listed at that store, the two-tap fix for a completely wrong pick.
  - **Brands:** the item's products grouped by brand (guessed from the product name), each brand with
    **Never** (not bought), **OK** (competes on unit price), **Prefer** (an upgrade: bought when at most
    20% dearer) or **Only** (no other brand at a store where this brand is listed). Each product also
    has **Never this one** (and **Allow again**); a product added from the search has **Remove**.
  - **Buy now / Can wait for a sale** switches the item's kind; **Usually buy − n +** sets the usual
    quantity (a number said by voice still wins); **Hold for a sale up to n days** sets a can-wait
    item's deadline.
  - **Words not set up yet** ("Corn flakes", "Can of drink", tagged *not set up* on the lists) open the
    same page: tap **Same as …** an existing item (remembered, so the words match it from now on; shown
    on that item's page as "Also means", with ✕ to forget it), or find the product and tap **Add**,
    which makes a new item (bought now, usually 1). An item made that way can still be merged into an
    existing one later (**Same as** on its page): its products move there.
  - These choices are kept in the app's database, on top of `setup.yaml` (which the app never writes),
    keyed by item name, brand and product id, so they survive a re-draft of the file. They change the
    Coles, Woolworths and delivery lists straight away.
- **Add an item** box, for typing instead of speaking. "2 milk" or "milk x2" sets the quantity.
- **Items set up and their prices** (`/items`): every item in `setup.yaml` (with the item pages'
  choices applied) and today's price of each product, to check the setup.
- The footer shows the date of the prices and whether Keep is being read.

### The rules, briefly

- Prices come from hotprices.org (one price per chain per day). The app keeps its own copy, one row
  per product per day, for the products in `setup.yaml` only, because hotprices sometimes throws a
  product's history away. The first time a product appears, its history is filled from today's
  hotprices file plus a Wayback Machine copy from April 2025 (back to September 2023).
- **Usual price:** the 90th percentile of prices within 91 days either side. **On special:** 30% or
  more below that.
- **Likely on sale:** in the product's own history, the share of days (when it wasn't already on
  sale) after which a sale started within the time left before the item is due. Hold when that is
  50% or more. The research found this well calibrated; predicting the sale date is not attempted.
- A can-wait item's deadline counts from the day it was added to the list.
- **Which product:** at each store, the acceptable product with the lowest unit price today (per kg,
  litre or each, specials included); the pack price when the products' sizes can't be compared.
  A product marked `upgrade: true` is bought instead when its unit price is at most 20% above that
  (`upgrade_margin`). the owner: "in general we buy the cheapest products, but we'll pay a little more to
  get the more expensive one, if it's heavily discounted." Worth grabbing and Holding go by that pick,
  and only sales that would make a product the pick count towards "likely on sale".

## Running it

It is one Docker Compose service, `shopping-list`, on sloth:

```sh
cd ~/shopping_list_optimiser
docker compose build && docker compose up -d    # start, or rebuild after a code change
docker compose logs -f           # what it is doing
docker compose restart           # not needed after editing setup.yaml
```

- The page, the Keep poll (every 3 minutes) and the price refresh (daily after 12:00, once
  hotprices has published) all run in that one process.
- Data lives outside git: `data/shopping.sqlite` (the list and price history) and
  `data/hotprices/` (cached downloads). The Keep token is in `secrets/keep.json`.
- The Caddy route `http://shopping.tv.home` is in `~/homeassistant-edge/config/Caddyfile` (lan-only,
  like the other `*.tv.home` routes). Port 8788 is published on IPv4 only; nothing is open to the
  internet.
- Tests: `docker compose exec shopping python -m pytest -q tests`. Keep is tested against a fake list.

## Editing the setup file

`setup.yaml` says what each item is. Edit it in any editor; the app re-reads it on the next page load,
and fetches prices for newly added products within five minutes.
If the file has a mistake, the page shows the error and keeps using the last good version.

```yaml
  - name: Butter                      # what the page shows; also matched against what is said
    aliases: [lurpak, salted butter]  # other ways of saying it (plurals match automatically)
    kind: can-wait                    # buy-now, or can-wait (held for a sale until the deadline)
    deadline_days: 45                 # optional; the default is in `defaults:` at the top
    quantity: 1                       # usual quantity; "add 2 ..." by voice overrides it
    upgrade_margin: 0.20              # optional; the default is in `defaults:` at the top
    products:                         # acceptable products; store is coles or woolies
      - {store: coles, id: 5394129, name: Lurpak Butter Slightly Salted 250g, upgrade: true}
      - {store: coles, id: 210160, name: Coles Salted Butter 500g}
```

- The `id` is the hotprices.org product id; the `name` is only for reading the file.
- At a store, the app shows the acceptable product with the lowest unit price, unless an `upgrade: true`
  product is within the margin (`upgrade_margin: 0.20` in `defaults:`, or per item). The page shows
  the unit price under the pack price; `/items` marks today's pick at each store with ✓.
- An item said by voice that matches no name or alias still shows on the list, marked
  **not matched yet**. Add an alias, or a new item, to match it.
- The file was drafted from the Keep history (330 ticked items) and corrected with the owner's answers to
  `plans/shopping-optimiser-v1/setup-review.mdx`: 212 items, 171 with products and 41 list-only.
- An item with `products: []` is list-only: it shows by name under Needed, with no price. Add
  `where: pharmacy` (or `vet`, `pet store`) and it goes to the Other shops page instead.
- List several products for variety (soft drink, berries, crackers): the cheapest per unit is shown.

To find product ids, draft entries from names and paste the output into `setup.yaml`, then check it:

```sh
docker compose exec shopping python scripts/draft_setup.py "baby wipes" "peanut butter"
docker compose exec shopping python scripts/draft_setup.py --open    # list items not matched yet
```

It lists the best guess per store and leaves the next few as `#` comments to swap in.

## Getting the Keep token (the owner, once)

The app reads the shared shopping list as **the bot account (`KEEP_EMAIL`)**, the bot account the list is
shared with. Google no longer allows a password login for this, so it needs a "master token", which
only someone who can sign in to that account in a browser can create. Until then the page footer
says "Keep: waiting for the Keep token" and the rest of the app works normally (use the Add box).

1. On a computer, open a **private/incognito** browser window and go to
   <https://accounts.google.com/EmbeddedSetup>.
2. Sign in as the bot account (`KEEP_EMAIL`) and accept the terms. The page may then sit on a spinner or a
   blank page; that is expected.
3. Open the browser's developer tools (F12) → **Application** (Chrome/Edge) or **Storage** (Firefox)
   → **Cookies** → `https://accounts.google.com`. Copy the **value** of the cookie named
   `oauth_token`. It starts with `oauth2_4/`.
4. Within about five minutes (the cookie expires quickly), on sloth run:
   ```sh
   cd ~/shopping_list_optimiser
   docker compose exec shopping python scripts/keep_token.py
   ```
   and paste the cookie when asked. The script swaps it for a master token, checks that it can read
   Keep, prints the lists it can see, and saves `secrets/keep.json` (readable only by its owner,
   never in git).
5. Within three minutes the footer shows `Keep: ok: copying from 'Shopping List' (read-only)`, and
   unticked items on the Keep list appear in the app.

**Read-only by default.** While the app is being tried out, Keep stays the household's real list:
the app copies unticked items in and never changes Keep. An item ticked or removed in Keep is closed
in the app; ticking in the app does not touch Keep. When everyone has moved to the app, set
`KEEP_CLEAR: "1"` in `compose.yaml` and run `docker compose up -d`; from then on items are moved
out of Keep (Keep becomes an empty inbox), as the notes below describe.

Notes:

- The token gives full access to the the bot account account, which is why a bot-only account is used.
  Keep `secrets/` private.
- The list is found by its title, "Shopping list" (any case); set `KEEP_LIST_TITLE` in
  `compose.yaml` if it is called something else.
- If Google rejects the token later (the footer says so), repeat the steps above.
- With `KEEP_CLEAR` on, only unticked Keep items are moved in. Ticked items in Keep are left alone; they are the history
  that the full setup draft will be built from.
- Nothing is lost between Keep and the app: an item is saved in the app's database before it is
  deleted from Keep, and an item seen twice is only added once.
