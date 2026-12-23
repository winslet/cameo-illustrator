/*
 * The Illustrator side of window.CameoHost: what main.js gets back when the
 * panel runs inside Illustrator.
 */

const test = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const path = require("node:path");

const SOURCE = fs.readFileSync(
  path.join(__dirname, "..", "js", "host-illustrator.js"), "utf8"
);

function loadHost({ reply, file = "{}", skin } = {}) {
  const seen = { scripts: [], unlinked: [] };
  function CSInterface() {}
  CSInterface.prototype.evalScript = (code, callback) => {
    seen.scripts.push(code);
    callback(reply);
  };
  CSInterface.prototype.getHostEnvironment = () => {
    if (skin === undefined) throw new Error("no skin");
    const color = { red: skin, green: skin, blue: skin };
    return { appSkinInfo: { panelBackgroundColor: { color } } };
  };
  const fakeFs = {
    readFileSync: () => file,
    unlinkSync: (name) => seen.unlinked.push(name)
  };

  const window = {};
  new Function("window", "CSInterface", "require", SOURCE)(
    window, CSInterface, () => fakeFs
  );
  return { host: window.CameoHost, seen };
}

test("extract reads the geometry file Illustrator wrote, then removes it", async () => {
  const payload = { ok: true, paths: [[[0, 0], [1, 1]]] };
  const { host, seen } = loadHost({
    reply: JSON.stringify({ ok: true, file: "/tmp/x.json" }),
    file: JSON.stringify(payload)
  });

  assert.deepStrictEqual(await host.extract(), payload);
  assert.deepStrictEqual(seen.scripts, ['cameoExtractGeometry("{}")']);
  assert.deepStrictEqual(seen.unlinked, ["/tmp/x.json"]);
});

test("extract fails with what Illustrator said", async () => {
  const failures = [
    [JSON.stringify({ ok: false, error: "No document is open." }), /No document is open/],
    ["EvalScript error.", /could not run the panel's script/],
    ["gibberish", /Unexpected reply from Illustrator: gibberish/]
  ];
  for (const [reply, expected] of failures) {
    await assert.rejects(loadHost({ reply }).host.extract(), expected);
  }
});

test("the theme follows Illustrator, and is left alone when it does not say", () => {
  assert.strictEqual(loadHost({ skin: 240 }).host.isLightTheme(), true);
  assert.strictEqual(loadHost({ skin: 50 }).host.isLightTheme(), false);
  assert.strictEqual(loadHost().host.isLightTheme(), null);
});
