// Node loads this before Playwright's server (see remote.py). The server may listen once, on the port it
// was given. Otherwise a client could open a second way in with browser.bind(), and still be there once
// the till has the browser.
const { Server } = require("net");
const listen = Server.prototype.listen;
let open = false;
Server.prototype.listen = function (...args) {
  const at = args[0] !== null && typeof args[0] === "object" ? args[0].port : args[0];
  if (open || String(at) !== process.env.SCOUT_DOOR) throw new Error("the browser has one door");
  open = true;
  return listen.apply(this, args);
};
