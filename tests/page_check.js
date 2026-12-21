// Runs the app page's own script against a running Sauti server, with a tiny stand-in
// for the window's page, and walks the first-use path: Speak with no voice, record,
// save, then Speak. Usage: node tests/page_check.js http://127.0.0.1:PORT
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const base = process.argv[2];
const html = fs.readFileSync(path.join(__dirname, "..", "sauti", "web", "index.html"), "utf8");
const script = html.match(/<script>([\s\S]*)<\/script>/)[1];
const idsInPage = new Set([...html.matchAll(/id="([^"]+)"/g)].map((m) => m[1]));

function makeElement(id) {
  const classes = new Set();
  const el = {
    id, value: "", textContent: "", hidden: false, disabled: false, checked: false, files: [],
    src: "", className: "", children: [], listeners: {}, scrolled: 0, focused: 0, played: 0,
    classList: {
      add: (c) => classes.add(c), remove: (c) => classes.delete(c), contains: (c) => classes.has(c),
      toggle: (c, on) => (on ? classes.add(c) : classes.delete(c)),
    },
    addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); },
    appendChild(child) { this.children.push(child); },
    append(...kids) { this.children.push(...kids); },
    scrollIntoView() { this.scrolled += 1; },
    focus() { this.focused += 1; },
    play() { this.played += 1; },
  };
  let inner = "";
  Object.defineProperty(el, "innerHTML", {
    get: () => inner,
    set: (v) => { inner = v; if (v === "") el.children = []; },
  });
  return el;
}

const elements = {};
const missing = [];
const document = {
  activeElement: null,
  getElementById(id) {
    if (!idsInPage.has(id)) missing.push(id);
    return (elements[id] = elements[id] || makeElement(id));
  },
  createElement: (tag) => makeElement("new-" + tag),
  querySelector: () => makeElement("main"),
};

const sandbox = {
  document, console, setTimeout, clearTimeout, setInterval, clearInterval, encodeURIComponent,
  Date, Math, Number, JSON, Object, Promise,
  fetch: (url, options) => fetch(base + url, options),
  confirm: () => true,
  URL: { createObjectURL: () => "blob:test" },
  Audio: function () { this.play = () => {}; },
  window: {},
};
vm.createContext(sandbox);
vm.runInContext(script, sandbox);

const $ = (id) => document.getElementById(id);
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
async function until(check, what) {
  for (let i = 0; i < 100; i++) { if (check()) return; await wait(50); }
  throw new Error("timed out waiting for: " + what);
}
function expect(ok, what) { if (!ok) throw new Error("FAILED: " + what); console.log("ok  " + what); }

(async () => {
  await until(() => $("folder") && $("folder").textContent, "the page to load its state");
  expect(missing.length === 0, "every element the script uses exists in the page" + (missing.length ? " (missing: " + missing + ")" : ""));
  expect($("speak").disabled === false, "Speak is not grayed out with no saved voice");
  expect($("needVoice").hidden === false, "the 'Record your voice first' notice shows");

  $("text").value = "Hello from Sauti.";
  await $("speak").onclick();
  expect($("recordArea").scrolled === 1, "pressing Speak with no voice takes you to the recording part");
  expect(/Record your voice first/.test($("status").textContent), "and says a recording comes first");

  await $("record").onclick();
  expect($("record").textContent === "Stop", "Record starts and the button turns into Stop");
  await $("record").onclick();
  await until(() => $("save").disabled === false, "the take to come back");
  expect(/seconds/.test($("recStatus").textContent), "the take's length is shown: " + $("recStatus").textContent.trim());
  expect($("preview").hidden === false && /\/api\/record\/preview/.test($("preview").src), "the take can be played back");

  $("voiceName").value = "Normal";
  await $("save").onclick();
  expect($("needVoice").hidden === true, "the notice goes away after Save");
  expect($("speak").disabled === false, "Speak is usable right after Save");
  expect($("voice").value === "normal", "the saved voice is selected");
  expect($("text").focused === 1 && $("sayArea").scrolled === 1, "Save takes you back to the text box");

  await $("speak").onclick();
  expect($("player").played === 1 && /\/outputs\/.+\.wav$/.test($("player").src), "Speak makes a clip and plays it");
  expect(/Saved on this Mac/.test($("status").textContent), "and says the clip was saved on the Mac");
  expect($("speak").disabled === false, "Speak is ready again afterwards");
  console.log("PAGE CHECK PASSED");
  process.exit(0);
})().catch((err) => { console.error(String(err.message || err)); process.exit(1); });
