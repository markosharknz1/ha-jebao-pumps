/*
 * Discovery tests for lovelace/jebao-pump-card.js.
 *
 * "Which pumps exist" has now been got wrong three times in a row, each
 * time only discoverable on someone's live Home Assistant: entity ids that
 * no longer contain the pump id (0.7.1), registries a card is not actually
 * guaranteed to be handed (0.8.0), and a pump that is currently offline and
 * therefore has no state attributes to read (0.8.1). The function has to
 * cope with any combination of those, so it is worth testing properly
 * rather than by hand each time.
 *
 * Run directly: node tests/card_discovery.test.js
 * (test_card_discovery.py runs this under pytest, and skips without node.)
 */
const assert = require("assert");
const fs = require("fs");
const path = require("path");
const vm = require("vm");

// JEBAO_CARD_JS points this at another build - used to check that a new
// test actually fails against the build that had the bug.
const CARD = process.env.JEBAO_CARD_JS || path.join(
  __dirname, "..", "custom_components", "jebao_local", "lovelace", "jebao-pump-card.js",
);

// The card is a browser module; give it just enough of a DOM to evaluate.
function loadCard() {
  const sandbox = {
    document: { createElement: () => ({ style: {} }) },
    HTMLElement: class {
      attachShadow() {
        return { innerHTML: "", getElementById: () => null, addEventListener() {} };
      }
    },
    customElements: { define() {} },
    console: { info() {} },
  };
  sandbox.window = sandbox;
  vm.createContext(sandbox);
  vm.runInContext(
    fs.readFileSync(CARD, "utf8") + "\n;__exports = { discoverPumpsDetailed, emptyStateHtml, CARD_BUILD, pumpOutage, outageLines, fmtDuration };",
    sandbox,
  );
  return sandbox.__exports;
}

const { discoverPumpsDetailed, emptyStateHtml, CARD_BUILD, pumpOutage, outageLines, fmtDuration } = loadCard();
const discover = (hass, dids) => discoverPumpsDetailed(hass, dids).pumps;

// Pump ids are mixed case and an entity_id only ever carries a lowercased
// copy of one - which is how a saved dids: value ends up not matching.
const PUMPS = [
  ["qp50gpt5i8h4mfkio0enik", "MDP-3500"],
  ["8MEhvOWgj4RE7LgwO0zMh8", "Nano ALW-10"],
  ["dd44ee55ff6600aa11bb22", "MOW-9 - Right"],
];
const ROLES = ["fan", "switchon", "mode", "flow", "schedule", "deviceclock", "last_contact"];

/*
 * health:
 *   "online"        - state object with the integration's tags on it
 *   "unavailable"   - state object, but Home Assistant strips
 *                     extra_state_attributes from an unavailable entity,
 *                     so the tags are gone
 *   "not_set_up"    - no state object at all; the config entry is still
 *                     retrying because the pump was unreachable at startup
 */
function makeHass({ renamed = true, tagged = true, entities = true, devices = true, health = {} } = {}) {
  const hass = { states: {} };
  if (entities) hass.entities = {};
  if (devices) hass.devices = {};
  for (const [did, name] of PUMPS) {
    const deviceId = `dev_${did.slice(0, 6)}`;
    const state = health[name] || "online";
    if (devices) hass.devices[deviceId] = { name, identifiers: [["jebao_local", did]] };
    const slug = name.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "");
    for (const role of ROLES) {
      const id = `sensor.${renamed ? slug : `jebao_${did.toLowerCase()}`}_${role}`;
      if (entities) hass.entities[id] = { platform: "jebao_local", device_id: deviceId };
      if (state === "not_set_up") continue;
      hass.states[id] = {
        entity_id: id,
        state: state === "unavailable" ? "unavailable" : "on",
        attributes: tagged && state === "online"
          ? { jebao_did: did, jebao_role: role, friendly_name: `${name} ${role}` }
          : { friendly_name: `${name} ${role}` },
      };
    }
  }
  // Something that is not ours, so counts are never trivially everything.
  hass.states["light.kitchen"] = { entity_id: "light.kitchen", state: "on", attributes: {} };
  if (entities) hass.entities["light.kitchen"] = { platform: "hue", device_id: "dev_hue" };
  return hass;
}

// -- outages ---------------------------------------------------------------
const MIN = 60 * 1000, HOUR = 60 * MIN;
const NOW = Date.parse("2026-12-01T12:00:00Z");
const iso = (offsetMs) => new Date(NOW + offsetMs).toISOString();

// The Nano pump dropped while Home Assistant was running: its controls are
// unavailable (and so untagged), while the sensors whose job is describing
// the outage stay up and say what is known about it.
function offlineHass(dropouts) {
  const hass = makeHass({ health: { "Nano ALW-10": "unavailable" } });
  const did = "8MEhvOWgj4RE7LgwO0zMh8";
  const add = (role, state, attributes) => {
    const id = `sensor.nano_alw_10_${role}`;
    hass.entities[id] = { platform: "jebao_local", device_id: "dev_8MEhvO" };
    hass.states[id] = {
      entity_id: id, state,
      attributes: { jebao_did: did, jebao_role: role, friendly_name: `Nano ALW-10 ${role}`, ...attributes },
    };
  };
  add("connectivity", "off", { last_contact: dropouts.last_contact });
  add("dropouts", "4", dropouts);
  return hass;
}

// Array.from, so the result is a host array: values that come back from the
// sandbox have the sandbox's own prototypes, which deepStrictEqual rejects.
const names = (pumps) => Array.from(pumps, (p) => p.name).sort();
const ALL = PUMPS.map(([, name]) => name).sort();

const tests = {
  "finds every pump under the original entity id naming"() {
    assert.deepStrictEqual(names(discover(makeHass({ renamed: false }), null)), ALL);
  },

  "finds every pump after the devices have been renamed"() {
    // 0.7.1's bug: renaming a device rewrites its entity ids, and discovery
    // was reading the pump id and each entity's role straight out of them.
    assert.deepStrictEqual(names(discover(makeHass(), null)), ALL);
  },

  "finds every pump when the frontend hands the card no registries"() {
    // 0.8.0's bug: a card is not guaranteed hass.entities / hass.devices.
    assert.deepStrictEqual(
      names(discover(makeHass({ entities: false, devices: false }), null)), ALL,
    );
    assert.deepStrictEqual(names(discover(makeHass({ devices: false }), null)), ALL);
  },

  "finds every pump when the integration is older than the card"() {
    // No tags published yet - the registry has to carry it.
    assert.deepStrictEqual(names(discover(makeHass({ tagged: false }), null)), ALL);
  },

  "still shows a pump that is offline right now"() {
    // 0.8.1's bug, and the one that actually bit: an unreachable pump has
    // no tags to find it by, and dropping it hides the pump at exactly the
    // moment you want to look at it.
    const hass = makeHass({ health: { "Nano ALW-10": "not_set_up", "MOW-9 - Right": "unavailable" } });
    assert.deepStrictEqual(names(discover(hass, null)), ALL);
  },

  "gives an offline pump its controls, not just whatever is still tagged"() {
    const hass = makeHass({ health: { "Nano ALW-10": "not_set_up" } });
    const pump = discover(hass, null).find((p) => p.name === "Nano ALW-10");
    assert.deepStrictEqual(Object.keys(pump.entities).sort(), ROLES.slice().sort());
    assert.strictEqual(pump.did, "8MEhvOWgj4RE7LgwO0zMh8", "pump id must keep its case");
  },

  "a dids: filter matches the pump id whatever its case"() {
    const hass = makeHass();
    for (const did of ["8MEhvOWgj4RE7LgwO0zMh8", "8mehvowgj4re7lgwo0zmh8"]) {
      assert.deepStrictEqual(names(discover(hass, [did])), ["Nano ALW-10"], `did ${did}`);
    }
  },

  "a dids: filter matches an offline pump too"() {
    const hass = makeHass({ health: { "Nano ALW-10": "not_set_up" } });
    assert.deepStrictEqual(names(discover(hass, ["8MEhvOWgj4RE7LgwO0zMh8"])), ["Nano ALW-10"]);
  },

  "a dids: filter also accepts a Home Assistant device id"() {
    // The pump id is no longer visible in the entity ids for anyone to copy.
    assert.deepStrictEqual(names(discover(makeHass(), ["dev_8MEhvO"])), ["Nano ALW-10"]);
  },

  "keeps the device's name, including after a rename"() {
    const pumps = discover(makeHass(), null);
    assert.ok(pumps.every((p) => ALL.includes(p.name)), JSON.stringify(names(pumps)));
    // ...and recovers it from the friendly names when there is no device
    // registry to read it from.
    assert.deepStrictEqual(names(discover(makeHass({ devices: false }), null)), ALL);
  },

  "reports what it could see when it finds nothing"() {
    const hass = { states: {}, entities: {}, devices: {}, };
    const html = emptyStateHtml(hass, null);
    assert.ok(html.includes(CARD_BUILD), "empty state must name the card build");
    assert.ok(/0 tagged/.test(html), html);
  },

  "says which pumps exist when a dids: filter matches none"() {
    const html = emptyStateHtml(makeHass(), ["no-such-pump"]);
    assert.ok(html.includes("no-such-pump"), html);
    for (const name of ALL) assert.ok(html.includes(name), `should offer ${name}: ${html}`);
  },

  // -- an unreachable pump says so ----------------------------------------

  "a reachable pump has no outage"() {
    const hass = makeHass();
    for (const pump of discover(hass, null)) assert.strictEqual(pumpOutage(hass, pump, NOW), null);
  },

  "a pump whose Connectivity sensor is off is offline, with the outage on record"() {
    const hass = offlineHass({ offline_since: iso(-3 * HOUR - 12 * MIN), last_contact: iso(-3 * HOUR - 13 * MIN), last_failure: "off_network" });
    const pump = discover(hass, null).find((p) => p.name === "Nano ALW-10");
    const outage = pumpOutage(hass, pump, NOW);
    assert.strictEqual(outage.loaded, true);
    assert.strictEqual(outage.since, NOW - 3 * HOUR - 12 * MIN);
    assert.strictEqual(outage.kind, "off_network");
    const lines = outageLines(outage, NOW);
    assert.strictEqual(lines.headline, "Unreachable for 3h 12m");
    assert.ok(/Not on the network/.test(lines.detail[0]), lines.detail[0]);
    assert.ok(/last seen/.test(lines.detail[0]), lines.detail[0]);
  },

  "the two kinds of failure read differently"() {
    const text = (kind) => {
      const hass = offlineHass({ offline_since: iso(-MIN), last_contact: iso(-2 * MIN), last_failure: kind });
      const pump = discover(hass, null).find((p) => p.name === "Nano ALW-10");
      return outageLines(pumpOutage(hass, pump, NOW), NOW).detail.join(" ");
    };
    assert.ok(/Not on the network/.test(text("off_network")));
    assert.ok(/not answering/.test(text("no_response")));
    assert.ok(!/network/.test(text("unknown")), "an unknown cause should not guess");
  },

  "a pump with no states at all is reported as not loaded"() {
    const hass = makeHass({ health: { "Nano ALW-10": "not_set_up" } });
    const pump = discover(hass, null).find((p) => p.name === "Nano ALW-10");
    const outage = pumpOutage(hass, pump, NOW);
    assert.strictEqual(outage.loaded, false);
    assert.ok(/Not loaded/.test(outageLines(outage, NOW).headline));
  },

  "a pump that has not answered since startup does not claim a last-seen time"() {
    const hass = offlineHass({ offline_since: iso(-20 * MIN), last_contact: null, last_failure: "off_network" });
    const pump = discover(hass, null).find((p) => p.name === "Nano ALW-10");
    const lines = outageLines(pumpOutage(hass, pump, NOW), NOW);
    assert.ok(!/last seen/.test(lines.detail.join(" ")), lines.detail.join(" "));
    assert.ok(/since Home Assistant started/.test(lines.detail.join(" ")));
  },

  "without a Connectivity sensor, dead controls still mean offline"() {
    // An integration from before 0.6.0 has no Connectivity sensor.
    const hass = makeHass({ health: { "Nano ALW-10": "unavailable" } });
    const pump = discover(hass, null).find((p) => p.name === "Nano ALW-10");
    assert.ok(pumpOutage(hass, pump, NOW), "every control unavailable should read as offline");
  },

  "durations read the way people say them"() {
    assert.strictEqual(fmtDuration(20 * 1000), "less than a minute");
    assert.strictEqual(fmtDuration(12 * MIN), "12 min");
    assert.strictEqual(fmtDuration(3 * HOUR + 12 * MIN), "3h 12m");
    assert.strictEqual(fmtDuration(52 * HOUR), "2d 4h");
  },

  "survives a hass with nothing in it"() {
    assert.deepStrictEqual(names(discover(undefined, null)), []);
    assert.deepStrictEqual(names(discover({}, null)), []);
    assert.deepStrictEqual(names(discover({ states: {} }, ["x"])), []);
  },
};

let failed = 0;
for (const [name, fn] of Object.entries(tests)) {
  try {
    fn();
    console.log(`  ok   ${name}`);
  } catch (err) {
    failed++;
    console.log(`  FAIL ${name}\n       ${err.message.replace(/\n/g, "\n       ")}`);
  }
}
console.log(`\n${Object.keys(tests).length - failed} passed, ${failed} failed (card ${CARD_BUILD})`);
process.exit(failed ? 1 : 0);
