# addisbeauty backend (Django)

Customers (registration + language), items & draws (English/Amharic, photos), the wallet ledger, bids,
draw settlement (lowest unique bid wins, otherwise the draw is extended), winner notifications, and the admin page.
More features are added step by step.

## 1. Open it in PyCharm
1. Unzip `bidcare_backend` somewhere like `C:\Users\omnim\PycharmProjects\bidcare_backend`
   (a **separate** folder from the bot).
2. PyCharm → **File → Open…** → choose the `bidcare_backend` folder → **This Window**.
3. **File → Settings → Project: bidcare_backend → Python Interpreter → Add Interpreter →
   Add Local Interpreter → Virtualenv Environment → New** → OK. Wait for it to finish.
4. Open the Terminal (**Alt+F12**). The prompt should start with `(.venv)`. Run:
   ```
   pip install -r requirements.txt
   ```

## 2. Create your `.env`
1. Copy `.env.example` to a new file named `.env` (same folder).
2. In the terminal generate two secrets (run the command twice):
   ```
   python -c "import secrets; print(secrets.token_urlsafe(50))"
   ```
3. Paste the first into `SECRET_KEY=`, the second into `BOT_API_KEY=`.
   Keep `DEBUG=1`. Leave `DATABASE_URL=` empty for now (uses a SQLite file, no install needed).

## 3. Create the database tables
```
python manage.py check
python manage.py makemigrations
python manage.py migrate
```
`makemigrations` creates the tables for `accounts`, `draws` and `wallet`. After an update it may print
new files such as `0002_...` for `draws` (the Bid table); that is expected.

## 4. Create your admin login
```
python manage.py createsuperuser
```
Pick a username and password (email can be blank).

## 5. Run it
```
python manage.py runserver
```
* Admin page: http://127.0.0.1:8000/admin/  (log in with the superuser) → **Customers**
* API docs (only when DEBUG=1): http://127.0.0.1:8000/api/v1/docs
* Health check: http://127.0.0.1:8000/api/v1/health

To start it with a button: **Run → Edit Configurations → + → Python**, Script path = `manage.py`,
Parameters = `runserver`, Working directory = the project folder.

## 6. Check everything works
```
python manage.py test
```
All tests should pass. If any fail, copy the output to me.

Try the API from the docs page: click **Authorize**, paste your `BOT_API_KEY`, then try
`POST /customers/register`. The new customer appears in the admin under **Customers**.

## 7. Add items and draws
**Quick way (demo data with photos):**
```
python manage.py seed_demo
```
This creates the 9 cosmetics items (English + Amharic names, photos), 5 open draws and 4 past draws with
winners. Remove it later with `python manage.py seed_demo --clear`.

**Your own items (admin → Items & Draws):**
1. **Items → Add item.** Fill the English name/description, the Amharic ones (optional: empty falls back to
   English) and upload a **photo** (it is resized automatically). Save.
2. **Draws → Add draw.** Pick the item, set the **bid fee**, the **highest allowed bid**, the **draw date & time**
   and tick **Is published**. Save. It appears in the bot's **New Bids** and **Upcoming draws**.
3. When a draw is finished, open it and fill **Result**: winner, winning bid and announcement time (all three).
   It then moves to the bot's **Past draws**. (Automatic winner selection comes in a later step.)
Draft draws (not published) and draws whose date has passed without a result are hidden from the bot.

## 8. Money and bids
* **Balance = the sum of the ledger.** Every deposit and bid fee is a line in **Wallet → Transactions**.
  Lines can never be edited or deleted; a mistake is fixed with a new correcting line.
  **Customers** shows each customer's balance.
* **Give a customer money (manual deposit):** Wallet → Transactions → **Add**: pick the customer, kind
  *Deposit* (or *Manual adjustment* for a negative correction), amount, note. A balance can't go below zero.
* **Test money for demos:** with `DEBUG=1` the bot's **🧪 Add 500 ETB test funds** button works (it needs
  `DEV_MODE=1` in the bot's `.env`). In production it is refused unless `ALLOW_DEMO_DEPOSITS=1`.
* **Bids** (Items & Draws → **Bids**) are read-only and visible to staff only. Placing a bid charges the fee and
  saves the bid in ONE database transaction. The database itself enforces **a different amount for each of a customer's bids** (at most 5 per draw, `MAX_BIDS_PER_DRAW`, each charged the fee)
  and a minimum bid of 0.01. A bid that fails (not enough money, draw closed, limit reached) changes nothing.
* The draws list shows how many bids each draw has.

## 9. Closing draws and picking winners
**The rule:** the bid range is the same for every draw: **0.01 to 100 ETB**. When a draw's time comes, the
**lowest amount entered by exactly one bidder wins** (bids 2, 2, 4, 5, 5 → 4 wins). The winner gets an **Order**
for exactly that amount (Items & Draws → **Orders**) and a message in Telegram; everyone else is told the result.
**If nobody has a unique bid, the draw is extended** by 24 hours (`DRAW_EXTENSION_HOURS` in `.env`), keeping the
original time of day. Existing bids stay in and new people can still join. Bidders are told once, on the first
extension.

**Run the settlement job.** While developing (`DEBUG=1`) you don't need to do anything extra:
**`python manage.py runserver` settles due draws by itself** every 30 seconds (you'll see
`Draw 3: WON (winner ..., 4.00 ETB)` lines in the console). Turn it off with `RUN_SETTLER_WITH_SERVER=0`
in `.env`; change the interval with `SETTLER_INTERVAL`.

In production (`DEBUG=0`) it is off, because a web server can have several workers. Run the job separately instead:
```
python manage.py settle_draws --loop 30     # keep running, check every 30 seconds (a second process)
python manage.py settle_draws               # once: put this in cron / a timer, every minute
```
It is safe to run twice or from two places: each draw is settled exactly once. A bid and a settlement of the same
draw can never overlap, so a bid is either counted or refused as closed. You can also select draws in the admin
and use **Settle selected draws now**.

**Notifications:** settling queues messages in the **outbox** (Items & Draws → **Notifications**: pending,
delivered or failed). The bot checks the outbox every 10 seconds (`NOTIFY_INTERVAL` in the bot's `.env`), sends
the messages in each customer's language and reports back. If the bot is offline nothing is lost: messages wait.
A message is given up on after 5 failed attempts, or at once if the customer blocked the bot.

**Test a whole settlement alone:**
1. Admin → Draws → add a draw whose **draw date is 3–4 minutes from now**, tick *Is published*.
2. `python manage.py demo_bids <draw id> 2 2 4 5 5` adds five fake bidders. (`demo_bids --clear` removes them later.)
3. In the bot, bid a number and see what happens when the draw is settled (the fake bids are 2, 2, 4, 5, 5):
   * bid **3** → 3 is unique and lower than 4, so **you win**;
   * bid **4** → 4 now appears twice, nobody is unique, so the draw is **extended** (tests that path);
   * bid **2** → 2 appears three times; the fake bidder with 4 wins and you get a "not won" message.
4. Wait for the date (with `runserver` running, or `settle_draws --loop 30` in a second terminal). Check the console, the bot and the admin.

## Payment and delivery
1. The winner gets a **Pay** button in the bot (or uses Profile → View orders). The amount is taken from the wallet.
   "Buy it for less" purchases are paid the same way.
2. The bot then asks where to deliver: a shared location, a Google Maps link or a description, plus optional
   instructions or a photo.
3. In the admin, open **Items & Draws → Deliveries**. Optionally write a *message to the customer* (courier, time)
   and save, then select the row and run **Send out for delivery**, and later **Mark delivered**. The customer is
   told at both steps and can follow it in the bot (short) and on the website (detailed).

Uploaded delivery photos are stored under `media/`; on a host without a persistent disk they are lost on redeploy.

## 10. API documentation (Swagger)
Open **http://127.0.0.1:8000/api/v1/docs** while the server runs with `DEBUG=1`. The raw spec (for Postman or
code generators) is at **http://127.0.0.1:8000/api/v1/openapi.json**. Both are switched off when `DEBUG=0`.

Every endpoint shows a summary, a description, an example request body, the success response and **each possible
error response with its real example**. Walk through it in this order:

1. **Authorize** (green button, top right): paste your `BOT_API_KEY`. The page remembers it.
2. `GET /health` → `{"status": "ok"}` (no key needed).
3. `POST /customers/register` → *Try it out* → keep the example → **201** with the customer. Run it again → **200**
   with `"created": false`. Change `phone` to another user's → **409 PHONE_TAKEN**.
4. `POST /wallet/{telegram_id}/demo-deposit` with `123456789` and `{"amount": "500"}` → `{"balance": "500.00"}`.
5. `GET /draws/open?lang=am` → pick a draw `id` (run `python manage.py seed_demo` first if the list is empty).
6. `POST /bids/place` with `{"telegram_id": 123456789, "draw_id": <id>, "amount": "5.25"}` → **201** with the new
   balance. Send it again → **409 DUPLICATE_AMOUNT** (a different amount places another bid and charges the fee again). Try `"amount": "100.01"` → **422 INVALID_AMOUNT**
   with `min` and `max`. Use a customer with no money → **402 INSUFFICIENT_FUNDS** with `balance` and `required`.
7. `GET /customers/{telegram_id}/bids` → your bid with its draw status; `GET /customers/{id}` → the new balance.
8. After a draw is settled: `GET /notifications/pending`, then `POST /notifications/{id}/result`, then
   `GET /customers/{id}/orders`.

The docs are generated from the code, so they can't drift: the examples live next to each field in `api/schemas.py`
(a class's `model_config = example({...})`), and each endpoint's description is its docstring. `python manage.py test`
fails if an endpoint loses its description, its 401/error responses or the examples.

## 11. Connect the Telegram bot
In the **bot's** `.env` add (same key as the backend's `BOT_API_KEY`):
```
BACKEND_URL=http://127.0.0.1:8000/api/v1
BOT_API_KEY=the-same-key
```
Start the backend first, then the bot. Register in Telegram → the customer shows up in the admin.
(Delete the bot's old `data/users.json` first so you can register again.)

## Switching to PostgreSQL (recommended before launch)
1. Install PostgreSQL from https://www.postgresql.org/download/windows/ (remember the `postgres` password).
2. Open **SQL Shell (psql)** (log in as `postgres`) and run:
   ```sql
   CREATE USER bidcare WITH PASSWORD 'choose-a-simple-password';
   CREATE DATABASE bidcare OWNER bidcare;
   ```
3. In `.env` set:
   ```
   DATABASE_URL=postgres://bidcare:choose-a-simple-password@localhost:5432/bidcare
   ```
   (avoid `@ : / # ?` in the password, or URL-encode them)
4. Run `python manage.py migrate` and `python manage.py createsuperuser` again (it's a new, empty database).

## API summary (all need `Authorization: Bearer <BOT_API_KEY>` except health)
| Method | Path | Purpose |
|---|---|---|
| POST | `/customers/register` | Register (201). Already registered → 200, nothing changes |
| GET | `/customers/{telegram_id}` | Read a customer |
| PATCH | `/customers/{telegram_id}` | Change language (`en` / `am`) |
| GET | `/draws/open?lang=am` | Draws users can bid on (soonest first) |
| GET | `/draws/past?lang=am` | Announced draws with the winner (shown as "Selam M.") |
| GET | `/customers/{id}/bids?lang=am` | The customer's OWN bids with draw state (never other people's) |
| GET | `/customers/{id}/bids/{draw_id}` | The customer's bid on one draw (404 `BID_NOT_FOUND`) |
| GET | `/wallet/{id}` | Balance, e.g. `"120.00"` |
| GET | `/wallet/{id}/transactions` | Ledger lines, newest first |
| POST | `/wallet/{id}/demo-deposit` | Test money (only while demo deposits are allowed) |
| POST | `/bids/place` | Charge the fee and place a bid |
| GET | `/customers/{id}/orders?lang=am` | What the customer won and owes |
| POST | `/orders/{order_id}/pay` | The winner pays from the wallet |
| GET | `/deliveries/{telegram_id}` | The customer's deliveries and their status |
| POST | `/deliveries/{delivery_id}/address` | Location / description / instructions / photo |
| GET | `/notifications/pending` | (bot) messages waiting to be sent; claimed for 5 minutes |
| POST | `/notifications/{id}/result` | (bot) `delivered` / `failed` / `retry` |
| GET | `/health` | Is it running (no key needed) |

Errors look like `{"code": "PHONE_TAKEN", "message": "..."}`. The bot translates the **code**
into English or Amharic. Codes: `PHONE_TAKEN` (409), `CUSTOMER_BLOCKED` (403),
`CUSTOMER_NOT_FOUND` (404), `INVALID_PHONE` / `INVALID_NAME` / `VALIDATION_ERROR` /
`NOTHING_TO_UPDATE` (422).
Bids add: `DUPLICATE_AMOUNT` (409, with `amount`), `TOO_MANY_BIDS` (409, with `max`, `placed`, `remaining`), `INSUFFICIENT_FUNDS` (402, with `balance`, `required`),
`DRAW_CLOSED` (409), `DRAW_NOT_FOUND` (404), `INVALID_AMOUNT` (422), `DEMO_DEPOSITS_DISABLED` (403). The bid range is fixed at 0.01–100 (`INVALID_AMOUNT` carries `min` and `max`).

## Photos
* Uploaded photos are stored in the `media/` folder and served at `/media/...` while `DEBUG=1`.
* Telegram's servers cannot open `http://127.0.0.1/...`, so the **bot downloads each photo and uploads it
  itself** (once; Telegram remembers it afterwards). Nothing to configure.
* For production, serve `/media/` with nginx or use cloud storage, and set `PUBLIC_BASE_URL` in `.env`.

## Safety notes
* **Use PostgreSQL in production.** It locks the customer's row while a bid is placed, so two bids at the same
  moment can't both spend the same money. (SQLite is fine for development; the project already asks it to take
  the write lock at the start of each transaction.)
* Money is stored as exact decimals, never floats.

## What is not built yet
* **Payment of the winning amount.** The winner's **Order** records what they owe (status *Awaiting payment*) and
  shows in the bot under Profile → View orders. Collecting the money (wallet or payment provider) and the real
  deposits come with the payments step; staff can mark an order paid or cancelled in the admin meanwhile.
* A limit on how many times a draw can be extended (today it repeats until someone is unique).

## Troubleshooting
* Winners aren't told → is the bot running? Look at **Notifications** in the admin: *pending* means the bot hasn't
  collected it (bot offline, wrong `BOT_API_KEY`); *failed* shows the reason (for example the user blocked the bot).
* A due draw isn't settled → is `runserver` running with `DEBUG=1` (or `settle_draws --loop 30` in another terminal)? The draw must be **published**. The first settlement happens ~3 seconds after the server starts, then every 30 seconds.
* Bot says "not enough balance" → the customer has no money yet: add a manual deposit or use the test-funds button.
* Bot shows a placeholder picture → the photo link isn't reachable from the bot (is the backend running?
  Check the bot console for `Photo ... failed`).
* Item missing in the bot → is the draw **published**, in the **future**, and without a result yet?
* `ModuleNotFoundError` → the terminal isn't using the `.venv`; re-run step 1.3–1.4.
* `Set SECRET_KEY in the .env file` → fill `SECRET_KEY` or set `DEBUG=1`.
* `401 Unauthorized` from the bot → `BOT_API_KEY` differs between the two `.env` files.
* `connection refused` with PostgreSQL → the PostgreSQL service isn't running, or the URL is wrong.
* Port in use → `python manage.py runserver 8001` (and change `BACKEND_URL`).
