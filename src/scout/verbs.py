"""What a page offers to click and type in, and which of it Scout refuses to touch.

Numbering the elements a page offers is guarded-browser-mcp's idea (MIT), as is refusing final
actions and sensitive fields: https://github.com/mickadoua/guarded-browser-mcp
"""

import re

from scout.approvals import one_line

MAX_ELEMENTS = 200
MAX_WORDS = 5_000  # one less than _DESCRIBE cuts at
MAX_TEXT = 5_000  # read gives the full text
MAX_PRESSED = 300  # characters on a button, all shown to the Owner

# Scout keeps the elements themselves, not marks on the page, so a page can't swap the numbers.
_FIND = """([maxElements, maxText, maxUrl]) => {
  const elements = [], shown = [];
  const wanted = 'a[href],button,input,select,textarea,summary,[role=button],[role=link],' +
    '[role=checkbox],[role=radio],[role=tab],[role=menuitem],[role=option],[contenteditable=true]';
  for (const el of document.querySelectorAll(wanted)) {
    if (elements.length >= maxElements) break;
    const box = el.getBoundingClientRect();
    if (box.width <= 1 || box.height <= 1 || box.right + scrollX <= 0 || box.bottom + scrollY <= 0 ||
        el.disabled || !el.checkVisibility({opacityProperty: true, visibilityProperty: true}))
      continue;
    const button = /^(button|submit|reset|image)$/.test(el.type || '');
    const text = [el.getAttribute('aria-label'), el.innerText, button && el.value, el.placeholder,
      el.labels && el.labels[0] && el.labels[0].innerText,
      (el.querySelector('img[alt]') || {}).alt, el.title, el.name]
      .find(t => t && String(t).trim()) || '';
    const href = el.tagName === 'A' && /^https?:/.test(el.href) && el.href.length <= maxUrl;
    elements.push(el);
    shown.push({
      kind: el.tagName === 'A' ? 'link' : el.tagName === 'SELECT' ? 'list'
        : el.matches('textarea,[contenteditable=true]') ? 'text field'
        : el.tagName === 'INPUT' && !button
          ? (/^(checkbox|radio)$/.test(el.type) ? el.type : 'text field')
        : 'button',
      text: String(text).slice(0, 500),
      href: href ? el.href : '',
      options: el.tagName === 'SELECT'
        ? [...el.options].slice(0, 30).map(o => o.label.slice(0, 80)) : [],
      checked: el.checked === true && /^(checkbox|radio)$/.test(el.type),
    });
  }
  const text = document.body ? document.body.innerText : '';
  return {elements, shown, url: location.href, title: document.title, text: text.slice(0, maxText),
          cut: text.length > maxText};
}"""

# Everything a click on this element could set off: itself, what it sits in, and what sits in it.
_DESCRIBE = """el => {
  const around = 'button,a,input,select,textarea,label,[role=button]';
  const nodes = new Set([el, ...el.querySelectorAll('button,input,[role=button]')]);
  for (let up = el.closest(around); up; up = up.parentElement && up.parentElement.closest(around))
    nodes.add(up);
  for (const n of [...nodes]) if (n.tagName === 'LABEL' && n.control) nodes.add(n.control);
  const attributes = ['aria-label', 'title', 'name', 'id', 'autocomplete', 'placeholder', 'alt'];
  const words = [];
  let submits = false;
  for (const n of nodes) {
    words.push(n.innerText, ...attributes.map(a => n.getAttribute(a)));
    if (/^(button|submit|reset|image)$/.test(n.type || '')) words.push(n.value);
    for (const label of n.labels || []) words.push(label.innerText);
    for (const image of n.querySelectorAll('img[alt]')) words.push(image.alt);
    submits ||= !!n.form && /^(submit|image)$/.test(n.type || '');
  }
  const here = location.href.split('#')[0];
  return {
    tag: el.tagName, type: el.isContentEditable ? 'text' : (el.type || '').toLowerCase(), submits,
    words: words.filter(Boolean).join(' ').slice(0, 5001),
    // A plain link to another page only opens it, and the provenance rule covers that.
    link: nodes.size === 1 && el.tagName === 'A' && /^https?:/.test(el.href)
      && el.href.split('#')[0] !== here,
  };
}"""

# shortcut: English only. Add other languages when Scout has an Owner who shops in them.
_FINAL = re.compile(
    r"\b(pay|paypal|buy|order|purchase|submit|send|confirm|book|reserve|subscribe|donate|bid"
    r"|transfer|delete|checkout|check out|authori[sz]e|(pay|buy)now"
    # Not the nouns alone: "Payment options" and "My bookings" only show something.
    r"|(complete|make|finish|finali[sz]e|place|take)( \w+){0,2} (payment|booking|reservation))\b",
    re.IGNORECASE,
)
# What press refuses even if the Owner says yes: paying is for the Owner.
_PAYS = re.compile(
    r"\b(pay(?! as you go)|paypal|buy|(re|pre|place)?order(?! of the)|purchase|subscribe|donate|bid|transfer|delete"
    r"|authori[sz]e|(pay|buy|order|book|donate)now"
    r"|(complete|make|finish|finali[sz]e|place|take|submit|confirm)( \w+){0,2} "
    r"(payment|booking|reservation|checkout|orders|bets?|donation)|set ?up( \w+){0,2} direct debit|(send|process|proceed with)( \w+){0,2} payment"
    r"|(complete|confirm|start|begin|activate)( \w+){0,2} (membership|subscription|trial)"
    # As orders, not as in "The Jungle Book" or "Family Reserve".
    r"|(and|to) (book|reserve)|(book|reserve) (now|online|today|here|it|this|your|my|an?|tickets?|tables?"
    r"|seats?|rooms?|slots?|appointments?))\b|^\W*(book|reserve)\b",
    re.IGNORECASE,
)
# The name of what goes in the basket can say anything: "Add Order of the Phoenix to basket".
_ADDS = re.compile(
    r"\badd (?:(?!pay|buy|place|purchase|checkout)\w+ ){0,30}?to (?:\w+ )?(?:basket|bag|cart|trolley)\b",
    re.IGNORECASE,
)
# A choice, not an order: "Next day, order by 8pm", "Pay by card".
_CHOICES = re.compile(
    r"\b(order (by|before|within|today for)|pay (by|with|in|on|using|later))\b",
    re.IGNORECASE,
)
# A look at what's in the basket: "Review your order".
_SHOWS = re.compile(r"\b(re)?view (your |my |the )?order\b", re.IGNORECASE)
_SENSITIVE = re.compile(
    r"\b(pass ?(word|code|phrase|wd)?|pwd|(credit|debit)?card(number|code|no)?|cc(num|number)?|cvv\d?|cvc\d?|csc"
    r"|security ?(code|answer)|memorable|iban|sort ?code|account ?(number|no)|otp|one time|verification|2fa|mfa"
    r"|pin|expiry|exp|secret|token|passport|ssn|national insurance)\b",
    re.IGNORECASE,
)
_TEXT_TYPES = {"text", "search", "email", "tel", "url", "number", "textarea"}


async def find(page) -> dict:
    """The page's text, and a numbered list of what can be clicked or typed in."""
    handle = await page.evaluate_handle(_FIND, [MAX_ELEMENTS, MAX_TEXT, 2_000])
    found = await handle.evaluate("({elements, ...rest}) => rest")
    found["links"] = [(e["text"], e["href"]) for e in found["shown"] if e["href"]]
    return found | {"handle": handle}


async def element(found: dict, ref: int):
    """The element with this number, as it is now."""
    if not 1 <= ref <= len(found["shown"]):
        return None
    handle = await found["handle"].evaluate_handle(
        "(all, i) => all.elements[i]", ref - 1
    )
    return handle.as_element()


async def describe(handle) -> dict:
    return await handle.evaluate(_DESCRIBE)


def why_not_click(about: dict) -> str:
    """Why Scout won't click this, or nothing if it will."""
    if about["submits"]:
        return "it submits a form"
    if len(about["words"]) > MAX_WORDS:
        return "it has too much text to check"
    words = _words(about["words"])
    if not about["link"] and (word := _FINAL.search(words) or _PAYS.search(words)):
        return f'it says "{word[0]}", so it may be a final action'
    if about["type"] == "file":
        return "it uploads a file"
    return ""


def why_not_press(about: dict) -> str:
    """Why Scout won't press this even with an Approval, or nothing if it will ask."""
    if not about["words"].strip():
        return "it has no words, so the Owner couldn't tell what it does"
    if len(about["words"]) > MAX_PRESSED:
        return "it has too much text to show the Owner"
    # "added", so that a product called "Book Light" doesn't start the label.
    words = _SHOWS.sub(" ", _ADDS.sub("added", _words(about["words"])))
    # A link can call itself a radio button, so its tag counts too.
    if about["tag"] == "INPUT" and about["type"] in ("radio", "checkbox"):
        words = _CHOICES.sub(" ", words)
    if word := _PAYS.search(words):
        return f'it says "{word[0]}", so it may pay or order'
    if about["type"] == "file":
        return "it uploads a file"
    return ""


def why_not_select(option: str, shown: dict) -> str:
    if option not in shown["options"]:
        return "that isn't one of the options shown"
    if word := _FINAL.search(_words(option)):
        return f'it says "{word[0]}", so it may be a final action'
    return ""


def why_not_type(about: dict) -> str:
    if about["type"] not in _TEXT_TYPES:
        return "it isn't a plain text field"
    if len(about["words"]) > MAX_WORDS:
        return "its label is too long to check"
    if _SENSITIVE.search(_words(about["words"])):
        return "it may be for a password, a card or a one-time code"
    return ""


def _words(text: str) -> str:
    """Split names like cardNumber and one_time-code into words."""
    return re.sub(r"(?<=[a-z])(?=[A-Z])|[\W_]+", " ", text)


def to_text(found: dict) -> str:
    lines = []
    for number, e in enumerate(found["shown"], 1):
        line = f'[{number}] {e["kind"]} "{one_line(e["text"], 80)}"'
        if e["href"]:
            line += f" <{e['href']}>"
        if e["options"]:
            line += " options: " + ", ".join(one_line(o, 80) for o in e["options"])
        lines.append(line + (" (ticked)" if e["checked"] else ""))
    cut = "\n\n(Cut. Use read for the full text.)" if found["cut"] else ""
    title = one_line(found["title"], 200) or found["url"]
    text = f"# {title}\n\n{found['url']}\n\n{found['text'].strip()}{cut}"
    return f"{text}\n\n## Elements\n\n" + ("\n".join(lines) or "None.")
