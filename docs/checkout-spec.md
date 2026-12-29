# Checkout

> **New, and not in v0.1.0.** This is on `main` only. It has been tested with a pretend shop, and has never paid at a real one.

Scout can fill a basket and go as far as the payment page. It can't pay. With a checkout service, it hands that page over to something that holds the Owner's card, asks the Owner, and pays. [Quartermaster](https://github.com/SimsJM/quartermaster) is one, and its [checkout spec](https://github.com/SimsJM/quartermaster/blob/main/docs/checkout-spec.md) defines the request and the answer. This page covers Scout's side, and why it's built this way: [decision 0005](adr/0005-a-checkout-takes-the-browser-over.md).

## What happens

1. The Agent opens the shop's payment page and calls `checkout` with the **name** of a card.
2. Scout copies the page's address, cookies and storage. Then it leaves the browser, and every session in it ends.
3. Scout sends them to the checkout service, with the address of the browser's second door.
4. The service's till comes in by that door. The browser process cuts off anything of Scout's that's still connected and lets nobody else in, ever.
5. The till opens the payment page itself, and the service asks the Owner, using what the till read there.
6. When the till leaves, the browser process ends. Docker starts it again with nothing in it.

Scout tells the Agent one of three things:

| Outcome | What Scout does next |
|---|---|
| Paid | The Agent is told to have the Owner look for the shop's email |
| Not paid: nothing was charged | The Agent is told to stop. Scout allows another checkout |
| Not certain | **Scout refuses another checkout on that shop's site for 24 hours**, or until it restarts. Any answer that isn't clear counts as this |

A clear "not paid" is the service saying so, a refused connection, or one of the statuses 400, 403, 413 and 423. A checkout service must send those four only when nothing can have been paid.

## Set it up

You need `main`, not v0.1.0: run `git switch main` in Scout's folder first. The browser runs in its own container, with none of Scout's tokens or files.

**1. Make its certificate.** Scout knows it as `browser`. Replace `scout.example` with this machine's name or address as your checkout service reaches it. For an address, write `IP:` instead of `DNS:`.

```bash
mkdir browser
openssl req -x509 -newkey rsa:2048 -nodes -days 365 -keyout browser/key.pem -out browser/cert.pem \
  -subj /CN=browser -addext subjectAltName=DNS:browser,DNS:scout.example
cp browser/cert.pem data/browser.pem
sudo chown -R 1000:1000 browser data
```

**2. Make its token, and add the checkout service's.** Whoever has the first one can use the browser.

```bash
(umask 077; echo "SCOUT_BROWSER_TOKEN=$(openssl rand -hex 32)" >> .env)
(umask 077; echo "SCOUT_CHECKOUT_TOKEN=<from your checkout service>" >> .env)
```

**3. Fill in `[browser]` and `[checkout]`** in `data/scout.toml`, as in `scout.example.toml`.

**4. Let the till in.** Run the Fence again with `TILL` set to your checkout service's address, and add the service to the ones Scout may use. In `compose.yaml`, change `127.0.0.1:9444` to this machine's own address. Then start both containers:

```bash
sudo AGENT=10.0.0.5 TILL=10.0.0.7 scripts/fence.sh 10.0.0.6:8080 10.0.0.7:8443
docker compose --profile checkout up -d --build
```

The till must run the same minor version of Playwright as Scout (see `uv.lock`), and trust `browser/cert.pem`.

Both containers need up to 3 GB of memory, so give the machine 8 GB.

## Limits

- One checkout at a time. While it runs, and for a few seconds afterwards, no Agent can use Scout.
- All sessions share the browser, so a checkout empties every Agent's basket.
- Only cookies and local storage are copied. A shop that keeps its basket in `sessionStorage` shows the till an empty page, and the till stops.
