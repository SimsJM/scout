// Stops a top-level page load when a server redirects it to another host. Playwright can't: it
// shows Scout only the first URL of a redirect chain. Scout then checks the new URL and, if the
// provenance rule allows it, opens it itself.
const TOP = { urls: ["<all_urls>"], types: ["main_frame"] };
const hosts = new Map();
// remote.py fills this in with a path no page can know, to turn the guard off once a till has the browser.
const STAND_DOWN = "";
let standing = true;

browser.webRequest.onBeforeRequest.addListener(
  ({ requestId, url }) => {
    const { host, hostname, pathname } = new URL(url);
    if (hostname === "hop-guard.invalid") {
      if (STAND_DOWN && pathname === STAND_DOWN) standing = false;
      return { cancel: true }; // Scout asking if this runs
    }
    const here = host.replace(/^www\./, "");
    const before = hosts.get(requestId);
    hosts.set(requestId, here);
    return { cancel: standing && before !== undefined && before !== here };
  },
  TOP,
  ["blocking"],
);
const forget = ({ requestId }) => hosts.delete(requestId);
browser.webRequest.onCompleted.addListener(forget, TOP);
browser.webRequest.onErrorOccurred.addListener(forget, TOP);
