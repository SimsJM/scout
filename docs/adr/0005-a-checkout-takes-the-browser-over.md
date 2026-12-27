# A checkout takes the browser over

An Agent that shops needs someone to pay. Scout can't: anything that controls a browser can read what's typed into it, so a Scout that types a card number has the card. Scout reads hostile pages all day, and is the last place a card should be.

So Scout hands the payment page to an outside service, and stops being able to reach the browser while the card is in it:

- **The browser can run in a process of its own** (`python -m scout browser`), in a container with none of Scout's tokens or files. Scout connects to it.
- **It has two doors.** When a till comes in by the second, the process cuts Scout's connections and refuses all others. That's enforced beside the browser, not by Scout, so a hijacked Scout can't stay behind. Playwright lets a client open another way into a browser (`browser.bind`), so the browser's server may listen only once, and the Fence lets Scout reach only the first door.
- **It ends after one checkout.** Nothing from the payment is there for the next page to find.
- **An unclear answer is never "not paid".** Scout then refuses another checkout at that shop for a day, because an Agent told "it failed" tries again, and the shop charges twice.

We considered:

- **The service driving Scout's own tab.** Playwright can't share a tab between two clients, and Scout would still be connected.
- **A separate browser for the till**, with the cookies copied to it. Simpler, but the shop would see the same visitor change browsers at the payment page, which looks like fraud. Here the till uses the same browser, so it looks the same.
- **A virtual machine for each purchase.** A stronger wall, for minutes of waiting and much more to run. A container that starts afresh does the same job unless a page breaks out of it.

The hop guard stands down once the till has the browser, because shops and banks send a payment to other hosts and back. The till has its own rules by then, and nobody else is in the browser.

The cost: a second container, and every Agent's session ends with each checkout.

PLAN.md: v0.2.
