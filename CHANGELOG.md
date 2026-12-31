# Changelog

All notable changes to this project are documented here.

## 0.9.1

- **Every pump's IP address is on its device page**, in the Device info
  card next to the model: "Aquarium Pump (WiFi+BLE) (IP 10.0.0.81)". Home
  Assistant's card has no address row of its own, so it rides on the model
  line. It is the address Home Assistant has on file, so it is shown for an
  unreachable pump too, and follows the pump if its address changes.
  Minimum Home Assistant is now 2024.8.

## 0.9.0

- **Fixed: a pump that was offline when Home Assistant started was missing
  from the card, and a card set to show only that pump said "no pump
  matched".** Setup gave up and retried later when a pump did not answer,
  which left it with no entities at all - and 0.8.0's card found pumps by
  what their entities publish, so it had nothing to find. Two changes:
  - **A pump now always loads, reachable or not.** Its controls show as
    unavailable, its Connectivity sensor reads Disconnected, and normal
    polling picks it up when it returns - no reload needed. Previously the
    one pump that was down was also the one pump with no outage on record.
    *Behaviour change:* the integration page no longer shows "Retrying
    setup" for an unreachable pump; look at its Connectivity sensor (or the
    card) instead.
  - **The card finds pumps from Home Assistant's registries and overlays
    what the entities publish**, instead of relying on either alone, so a
    pump whose entities have no state is still listed.
- **Fixed: the card editor's Pump dropdown was blank** when the saved pump
  id differed from the list only by letter case (pump ids are mixed-case;
  entity ids carry a lowercased copy). A saved pump that no longer exists
  is now shown as "… - not found" rather than as an empty box, and the
  "no pump matched" message lists the pumps that *are* available.
- **An unreachable pump says so on the card.** In place of a set of dead
  controls it shows an Offline badge, how long it has been unreachable,
  whether it has dropped off the network (check power and WiFi) or is on
  the network but not answering, and when it was last seen. The schedule
  section is hidden while it is down, since it would read "none set".
- **New: Reliability sensor.** Uptime over the last 24 hours as a
  percentage, with the 7-day figure, outage counts, total downtime and the
  longest outage as attributes. The Dropouts count only ever goes up and
  cannot tell six seconds from six hours; a percentage can be compared
  between pumps and graphed. It only counts time the pump was actually
  being watched, so it starts honest rather than at a spotless week. The
  outage log it is worked out from now keeps 50 entries instead of 20.
- **New: Download diagnostics** (device page → ⋮ → Download diagnostics).
  One file with the integration and card versions, what Home Assistant has
  registered for the pump, every entity's current state and whether the
  card can see it, the last decoded status, why polling is failing and the
  outage history. The pump's cloud id and MAC are removed everywhere they
  appear, including inside entity ids and error text; the LAN address is
  kept.
- **Changed: the "pump offline" notification now waits 5 minutes** before
  it appears, so a WiFi blip does not raise one. Under **Configure** on
  each pump you can change the delay (0 = immediately, as before) or switch
  the notification off. The `jebao_local_dropout` and
  `jebao_local_reconnected` events are unchanged and still fire the moment
  it happens.
- **Fixed: the downtime figures froze while a pump stayed down.** Home
  Assistant only tells entities about the first failed poll in a run, so
  "offline for" stopped at the moment of the drop until the pump returned.
- **New: firmware and hardware versions on the device page**, read from the
  pump's discovery reply (which was already being received and discarded).
  Useful for spotting whether the pumps that drop share a firmware.
- **Schedule and program writes are now read back.** A control frame is
  acknowledged when it is received, not when it is acted on, so a pump that
  took only part of a program would have been left running half of it with
  nothing to say so. After writing, the slots are read back and compared;
  any that did not take are re-sent one per frame, and if they still do not
  match the service call fails naming the slots, instead of reporting
  success. A program that could not be confirmed does not switch the
  pump's timer on. **Schedule writes have still not been run against a real
  pump** - this makes a failure visible; it does not prove the writes work.

## 0.8.0

- **Fixed (properly this time): the card could still find no pumps.** 0.7.1
  stopped discovery reading the entity ID, but moved it onto Home
  Assistant's entity and device registries - which a card is not actually
  guaranteed to be handed. Every entity now simply publishes which pump it
  is on (`jebao_did`) and what it does on that pump (`jebao_role`), and the
  card reads those. State attributes are there for every user in every
  frontend context, so discovery no longer depends on the registries, on
  entity ID naming, or on anything a rename touches. The registry and
  pattern-matching paths remain as fallbacks, so a card newer than the
  integration still works. **This needs both the integration update and a
  Home Assistant restart to take effect.**
- **An empty card now says why it is empty.** It reports the card build,
  which discovery path answered, and what it could see - states, tagged
  entities, registry entities and devices. "No pumps found" on its own was
  the one thing you could already tell by looking at it, and gave no way to
  distinguish a stale cached card from a frontend that hands cards no
  registries from a `dids:` filter that matches nothing. The card also
  prints its build to the browser console on load, so "did my update
  actually reach the browser?" can be answered in one glance.
- **Fixed: the "no devices found" step of setup rendered a translation
  error.** Scanning a network where every pump was already configured (or
  where none answered) showed Home Assistant's raw
  `Translation [formatjs Error: MISSING_VALUE]` text and an untranslated
  `no_devices_found` key: that branch reused the device-picker step, whose
  description is written around placeholders it did not supply. It now has
  its own step, which says what actually happened and rescans when you
  submit it. A test now renders every form the config flow can show and
  fails if any placeholder or error key is missing.

## 0.7.1

- **Fixed: the card found no pumps once a device had been renamed.** The
  Jebao Pump card said "No jebao_local pumps found" next to a perfectly
  working integration. Renaming a device in Home Assistant offers to
  rename all of its entity IDs to match, and the card was reading both
  the device id and each control's role out of the entity ID - so the
  moment IDs stopped looking like `jebao_<did>_<suffix>`, discovery
  returned nothing. It now groups by device, takes the device id from the
  device's own registry identifiers, and works out each control's role by
  stripping whatever prefix that device's entity IDs share. That covers
  both the original naming and any rename, so the card survives being
  tidied up. A `dids:` list in an existing card config keeps working, and
  now accepts a Home Assistant device id too.

## 0.7.0

- **New: Response time sensor.** Round-trip time of each successful poll,
  per pump. The shape over time is what matters: latency climbing over
  minutes before a pump disappears means interference or range, while
  latency sitting flat at its usual ~110ms and then stopping means the
  pump lost its AP, its DHCP lease or its power. A dropout count alone
  can't separate those, and they have completely different fixes. It
  reports nothing while a pump is unreachable, so the outage shows as a
  gap in history rather than a stale flat line implying all was well.
- **Dropouts now record *how* a poll failed**, not just that it did:
  - `off_network` - it didn't answer a discovery broadcast either, so it
    isn't on the network at all (power, the AP, a DHCP lease).
  - `no_response` - it answers discovery but won't hold a TCP session.
    This is the firmware-hang signature.

  The kind is on the Dropouts sensor as `last_failure`, and is stored
  against each logged outage, so a week of them shows whether they were
  all the same failure or a mix. This reuses the discovery broadcast the
  integration already performs on its third retry, so it costs no extra
  traffic.

## 0.5.0

- **New: per-pump dropout diagnostics.** Two diagnostic sensors on every
  pump turn "they seem flaky" into something measurable:
  - **Last contact** - when the pump last answered a poll.
  - **Dropouts** - how many times it has fallen off the network, counted
    once per offline episode however many failed polls it spans, with the
    recent outages (start, end, duration) in the attributes.

  Both stay available while the pump is offline, which is the whole point
  of them - every other entity goes unavailable exactly when you want to
  know what happened. Both are recorded in Home Assistant's history, so a
  pump that drops every night at 2am for three hours shows up as a
  pattern rather than a vague impression - and that pattern usually
  points at the cause (an AP reboot, a DHCP lease expiring, interference).
- The count and the outage log survive a Home Assistant restart, and an
  outage running across a restart is counted once, with its duration
  spanning the restart rather than being split in two.

## 0.4.2

- **New: speed programs.** `jebao_local.set_program` takes a sequence
  like "100% for 4 hours, then 40% for 6 hours" and writes it into the
  pump's own 48 daily timer slots - the same idea as per-channel light
  programs in the AIPAI app. Because it lives **on the pump**, it keeps
  running when Home Assistant is off. Steps take `hours` or `minutes`,
  a `start` time, and `repeat: true` tiles the pattern around the whole
  day. Steps crossing midnight are split automatically. Any old program's
  leftover slots are cleared, and the pump's timer is switched on so the
  program actually runs. `jebao_local.clear_program` erases it.
- **Program editor in the Jebao Pump card.** Open a pump's Schedule and
  choose *Build program* (or *Edit as program* to load what's already on
  the pump). Each step is a mode, a speed slider and a length in hours and
  minutes; steps can be added, reordered and removed. A 24-hour bar chart
  redraws as you edit, showing exactly what will be written, how many of
  the pump's 48 slots it uses, and a red marker for the current time.
  Programs that can't fit are caught before anything is sent, and errors
  from the pump are shown in the editor with your steps kept.
- **Changes show as in progress until the pump confirms them.** After the
  first write, Home Assistant holds its next re-read of the pump for up to
  10 seconds, so a second delete used to look like it had done nothing -
  easy to click again and again. A period being removed is now greyed out
  and marked "Removing...", "Clear all periods" becomes "Clearing...", and
  a program being written shows "Writing program - waiting for the pump to
  confirm". Each clears as soon as the pump reports the change, or says so
  if it never does.
- The Schedule view now also shows the pump's current program as the same
  24-hour chart, lists periods in time order, and has *Clear all periods*.
- Schedule mode names now come from each pump's own data instead of a
  table built into the card, which had no entry for filters and return
  pumps and gave DC Pump Pro the wrong names. Those pumps show their speed
  as a *level* rather than a percentage.
- **Modes by name.** A step can say `mode: constant flow` instead of a
  number. A step with no mode keeps the pump's current one - carried over
  **by name, not number**, because the schedule numbers modes differently
  from the live setting: on a base wavemaker, live mode 0 is "classic
  wave" but schedule mode 0 is **stop**. Copying the number would have
  programmed the pump to halt. Where the current mode can't be worked
  out safely, the service asks for an explicit mode instead of guessing.
- **Schedules now work on 8 more products.** Aquarium pumps, external
  filters, outdoor pumps and speed controllers use a 6-byte slot layout
  that wasn't decoded, so `set_schedule_slot` rejected them outright.

- **New: timed off.** `jebao_local.timed_off` turns pumps off now and
  switches them back on by itself - either `minutes: 20` or `until:
  "07:00"` - for feeding and maintenance. `jebao_local.cancel_timed_off`
  ends it early. Both take a list of devices, or none at all to mean
  every Jebao device, since "everything off while I feed" is the common
  case.
- **The deadline survives a restart.** It's written to `.storage`, so if
  Home Assistant restarts (or is updated, or crashes) while a pump is
  off, the pump is still switched back on - immediately if the deadline
  passed in the meantime. Until now the only timed-off in this
  integration was the card's feed countdown, which was a `setInterval` in
  the browser: closing the tab left the pump stopped indefinitely. A reef
  tank with no flow is a bad enough outcome that a restore failure also
  retries for 3 minutes before it gives up and logs an error telling you
  to switch it on manually.
- A pump that was **already off** when the timer was set is left off at
  the deadline rather than switched on. Only the power attribute is
  touched - mode, speed and schedule are the device's own and come back
  with it, so a timer can never overwrite a change made while it ran.

## 0.4.1

- **Roughly 7x faster.** Home Assistant was reconnecting and logging in to
  each pump on every single poll. Measured against real hardware, the
  handshake costs ~718ms against a ~110ms read - so **87% of every poll
  was overhead**, and pressing a control cost two of those round trips
  (the command, then the read-back) before the UI moved. The connection
  is kept open again: steady-state polls now take ~110ms instead of
  ~830ms, and controls respond in a fraction of the time.
- This undoes an incorrect assumption from 0.3.0. That release started
  opening a fresh connection per operation because the protocol
  documents a heartbeat "every 4 seconds" and idle sessions were assumed
  to be dropped without it. Testing that directly against a pump: a
  session sits idle for **90 seconds** with no heartbeat and still reads
  fine. The connection resets that prompted the change were the socket
  leak fixed in 0.2.3, not idle timeouts.
- All the protections added since are kept: a failed operation still
  closes and drops its connection so the next one reconnects, reads are
  still bounded by a timeout, and an unreachable pump still reports a
  clean message rather than a traceback.
- Now that a poll is cheap, the poll interval can usefully be lowered
  (Settings > Devices & Services > Jebao Local > Configure). The default
  stays at 10s so nothing changes for existing setups.

## 0.4.0

- **Fixed wrong on/off and mode readings on 21 of the 48 products** -
  every wavemaker and every doser. Devices pack their switches and modes
  into a group of bits that they send as a single big-endian number, so
  the first switch lives in the *last* byte of that group. Writing
  already accounted for this (it was confirmed against a real captured
  command from the official app), but reading did not, so anything whose
  bit group spans more than one byte was decoded from the wrong bits.
  Verified against three live wavemakers: all three reported themselves
  **powered off, Linkage "Slave", AutoMode "Stop"** while actually
  running, Independent, on Classic wave. Reading and writing now share
  one implementation so they cannot drift apart again, and a test asserts
  that what is written to any bit is what is read back, on every product.
  This is almost certainly the cause of the long-standing note that
  "reading back live power state is unreliable for manually-toggled
  pumps" - that was this bug, not the hardware.
  Credit to **chrisc123/jebao_aqua-homeassistant**, whose independent
  `gizwits_lan` implementation made the difference visible.
- Bit-group width is now taken from how far the group actually extends
  rather than how many bits are in use. The two agree on the wavemaker
  but not in general, which also made writes wrong on the D-D Marine
  Light.

## 0.3.2

- **The wave-mode dropdown was empty on 16 of the 48 products** - including
  the Local Wavemaker Pro. `Mode` is only a declared enum on 13 products;
  on 3 others it's a plain number and on 13 more it's a simple on/off, but
  the card always drew a dropdown and read options that weren't there.
  It now renders whichever control the attribute actually is, so an empty
  dropdown is no longer possible.
- **The Pro pumps' wave modes now have names.** Those products list their
  9 modes (Pulse wave, Sine wave, Constant flow, Random wave, Tidal,
  Nutrient delivery, Circulation, Feed mode, Custom wave) only in the
  schema's description text, so Home Assistant showed a 0-255 number box
  instead of a mode picker. Those are now read out of the schema and
  offered as a proper dropdown. The numbering genuinely differs between
  products - the Wavemaker Pro and DC Pump Pro disagree on what 0, 1 and
  2 mean - so it's parsed per product rather than assumed.
  **Note:** on those 3 products the Mode/AutoMode entity changes from a
  `number` to a `select`; any automation referencing it needs updating.

## 0.3.1

- **Newly added pumps get a config entry title that doesn't repeat the
  model.** Home Assistant's integration page nests device-under-config-
  entry, and the entry title was the bare product name - so that page
  showed e.g. "Aquarium Pump (WiFi+BLE)" on the entry row and again as
  the device's model line directly beneath it. New entries now use the
  same distinguishing name the device gets ("Aquarium Pump 9e01"). The
  two-row nesting itself is Home Assistant's own layout and can't be
  collapsed, but it no longer reads as the same text twice.
  **Existing entries are untouched** - Home Assistant never retitles one,
  and renaming is yours to do via the gear icon on that row.

## 0.3.0

- **Connections are no longer held open between polls**, which should be
  the real end of the `Connection reset by peer` errors. The protocol
  expects a heartbeat ping/pong roughly every 4 seconds on an open
  session, and this integration never sent one - so a connection kept
  alive across a 10-second poll interval sat idle longer than the pump
  tolerates and was dropped, leaving every poll to trip over a dead
  socket. Rather than run a heartbeat task per pump, each read and write
  now opens its own short-lived connection and closes it. On a LAN the
  extra handshake costs milliseconds, and it leaves the pump - which has
  very few connection slots - with no long-lived connection from Home
  Assistant at all.
- A failed poll now costs the pump one connection attempt rather than
  three: with a fresh connection every time there is no stale socket for
  an immediate retry to clear, so it goes straight to rediscovery.

## 0.2.3

- **Fixed a connection leak that could make a pump start refusing
  connections.** If a connection opened but the login that follows it
  failed, the socket was never closed - and a read failure discarded the
  session without closing it either. Every failed poll leaked one
  connection to a device that tolerates very few, which is a plausible
  cause of the `Connection reset by peer` errors that led here in the
  first place. Both paths now close properly.
- **A pump that can't be reached now reports a clean "cannot reach"
  message** instead of an "Unexpected error fetching ... data" traceback.
  The final retry after rediscovery sat outside the error handling, so a
  failure there escaped raw.
- **A stalled read can no longer stop a pump updating until a restart.**
  Home Assistant puts no time limit on an integration's update, so a read
  on a half-open socket (peer gone without saying so) waited forever.
  There's now a 10-second ceiling on a connect+read cycle.
- Writes get the same treatment: they retry once on a fresh connection
  rather than reusing one the pump has already dropped.

## 0.2.2

- **Device names no longer just repeat the model.** The device name and the
  model were both set to the same product string, so Home Assistant's
  device list showed e.g. "Local Wavemaker (WiFi+BLE)" with
  "Local Wavemaker (WiFi+BLE)" as its own subtitle - and two identical
  pumps were told apart only by HA appending "2". Devices now default to
  the product name plus the last 4 of their MAC ("Local Wavemaker a4d4"),
  which matches the identifier shown on the device page and in the
  discovery picker, while the model line keeps the full product name.
  Any name you have set yourself is untouched - Home Assistant stores
  those separately.

## 0.2.1

- **Every device now shows its IP and MAC address.** Some devices showed a
  MAC and others showed nothing: the MAC is only on the device page when
  the config entry has one stored, and entries added before discovery
  started capturing it had none. Those are now backfilled automatically
  from the pump on startup (in the background, so it can't delay startup
  or fail setup if a pump is briefly unreachable). Home Assistant's device
  page has no field for an IP at all - it was only ever behind the "Visit"
  link - so both values are now also plain diagnostic sensors. The IP one
  tracks the live address, so it stays right after DHCP moves a pump, and
  both deliberately stay available when a pump goes offline, since that's
  exactly when you want to look them up.

## 0.2.0

**If you installed via HACS before this, you were running 0.1.0** - HACS
installs the latest GitHub *release*, not the default branch, and 0.1.0
was the only release for a long time. Everything below (including the two
bug fixes from the first live install) had been merged but never
released, so it never reached anyone's Home Assistant. Upgrading fixes,
among other things, the blocking-I/O warning and the "Error adding
entity" that stopped every fault binary_sensor from registering.

- **The integration icon now fills its frame in HACS and Home Assistant**,
  matching how the AIPAI light integration's does. It was a circular badge,
  which leaves empty corners inside HA/HACS's own square container and so
  rendered noticeably smaller than neighbouring integrations; it's now a
  filled rounded square. Also dropped the separate `logo.png`/`logo@2x.png`
  from `brand/`: they were portrait, where home-assistant/brands prefers
  landscape, and the brands docs say to ship only the icon when there's no
  distinct landscape logo - the icon is then used as the logo everywhere,
  which is what AIPAI does. The README banner moved to `docs/logo/` and was
  regenerated to match. Icons are now produced by a committed, repeatable
  script (`tools/make_brand_icons.py`) instead of the previous ad-hoc
  browser-canvas rasterisation.

- **The product catalog went from 30 to 48**, and four classes of device
  data that were being silently thrown away now reach Home Assistant.
  The original catalog was built by listing the app's bundled
  `productConfig` folder (42 files) - but that's a *cache*, not a list of
  supported products. The app's own JS declares **62** product keys, so 22
  were invisible to this project from day one (almost all of them "Pro"
  variants and newer multi-head dosing pumps - the bundled cache is
  effectively a snapshot of the older product line). 19 of the 22 speak
  the LAN protocol; 18 are now bundled.
  - **Fault "alert" flags were never surfaced.** 54 attributes across the
    new products - `OpenCircuit`, `OverTemp`, `OverCurrent`, and two
    literally named `Fault_*` - used a datapoint type no platform
    handled, so an over-temperature condition the device was actively
    reporting simply never appeared. They're binary sensors now.
  - **`uint16` values were never decoded** - light colour temperature
    (Kelvin) and dosing-pump liquid volumes. This one affected two
    products that have been bundled since the very first release, so
    those readings have been missing all along.
  - Read-only status values (`time1`) now get a diagnostic sensor, and the
    D-D marine light's power switch (named `Light_On`, matching neither
    of the two names we looked for) is now found.
  - A coverage sweep now confirms **no attribute on any of the 48
    products fails to surface as an entity** - it was 74 before.
- **Local Wavemaker Pro is now supported** (30th bundled product). It had
  no schema anywhere in the vendor app's local assets - the app fetches
  that one from Gizwits at runtime. Turns out that endpoint is plain HTTP
  and needs only the app's application-id, so no emulator or TLS
  interception was needed; `tools/fetch_product_schema.py` replays the
  request and can add any other missing product the same way. Validated by
  re-fetching products we already had known-good schemas for and diffing
  (byte-for-byte identical) before trusting it for one we didn't.
  - **Schedule slots are per-product now, because the Pro's are 9 bytes
    with different fields** (`feed_time` + `cust_wave_freq` where the base
    wavemaker has `pulse_tide`), and its wave modes are numbered
    differently (pulse/tidal/nutrient/circulation/custom). Slot length and
    field layout are read from each product's own schema rather than
    assumed - previously an 8-byte slot was hardcoded, which would have
    made the Pro's Schedule sensor fail on every poll. An unrecognised
    slot layout is refused rather than guessed at.
  - The card picks the right mode names and input fields per product, and
    the Schedule sensor publishes its `slot_len` so this works even before
    any periods are programmed.
- **Discovery now finds devices it used to miss, and says what they are.**
  Two real problems, both found from a user's actual 5-pump network:
  - `discover()` sent exactly *one* UDP broadcast, so a single dropped
    packet (in either direction - these are cheap WiFi modules, often on
    congested 2.4GHz) meant a pump simply never appeared. Only 4 of 5
    showed up consistently. The probe is now re-sent several times across
    the listen window, deduplicated by device id. `discover_one()` (the
    manual-IP path) retries the same way and now returns as soon as the
    device answers instead of always waiting out the full timeout.
  - The picker listed raw Gizwits cloud IDs
    (`DBaDWkpGq20NUtEw8ysPRw (10.42.1.88, product_key=50dbc922...)`),
    which tell a person nothing - and are actively useless with several
    identical pumps. It now shows the product's English name, its IP, and
    the last 4 of its MAC (to cross-reference against a router's client
    list): `Local Wavemaker (WiFi+BLE) - 10.42.1.82 (MAC ...9e01)`.
    Models this integration has no schema for are labelled as unsupported
    up front, instead of only failing after you pick one.
  - Devices that are already configured are no longer silently absent:
    the form says how many were found and how many aren't listed because
    they're already set up, so a missing pump doesn't look like a
    discovery failure.
- **Clock sync + a visual schedule editor in the card.** The 48 timer
  slots fire off the pump's own internal clock, which nothing but the
  vendor app had ever set - so a new `jebao_local.sync_clock` service
  writes Home Assistant's current local time to the pump
  (`YMDData`/`HMSData`, encoding confirmed from the vendor app's own
  `sendLocalTime` function), and a diagnostic "Device clock" sensor makes
  drift visible. The Jebao Pump card gained a collapsible Schedule
  section: each programmed period shown as a row with edit/delete, an
  add form with time pickers and a mode dropdown (defaults matching the
  vendor app's own new-slot defaults), and the device clock with a Sync
  button - so schedules are programmed visually instead of by
  hand-filling service-call fields. Browser-verified against a mocked
  Home Assistant including the mid-edit-refresh case; not yet verified
  against live hardware (same standing as the schedule write itself).
- **Translated the remaining Chinese labels shown in the UI.** Checked the
  vendor app's own bundled i18n data first (it embeds 53 per-product
  `language:{en:{...},zh:{...}}` objects) - real finding: even in "English"
  mode, the app itself never translates a single datapoint label or enum
  value, only unrelated things like company info and fault messages. No
  vendor English source existed to adopt, so this project translated the
  actual (small, closed) set itself: wave modes, a linkage (master/slave)
  selector, calibration steps, and a day/night light-cycle selector - about
  20 distinct terms across all 29 bundled schemas. Wave-mode selects
  (`Mode`/`AutoMode`) and the `Linkage`/`CALSet` selects now show English
  option labels via HA's own entity `state` translations (the underlying
  value the protocol writes is untouched); the synthesized `State` sensor's
  "Running (X)" text is translated too, in Python, since HA's translation
  layer doesn't reach into a sensor's own formatted string.
- **Schedule programming** - the 48 daily timer slots (`AutoTime00`..
  `AutoTime47`) are now readable and writable, closing the last item on the
  status table. The 8-byte-per-slot format
  (`[startHour, startMinute, endHour, endMinute, mode, flow, frequency,
  pulseTide]`) was never actually confirmed before now - only an unverified
  Phase 1 guess existed. Confirmed this time from three independent static
  sources agreeing byte-for-byte: the vendor app's own `encode`/`decode` JS
  functions, the schema JSON's own byte_offset spacing, and the schema's own
  per-attribute description text (see SPEC.md Phase 15 for the full trail).
  New `jebao_local.set_schedule_slot` / `jebao_local.clear_schedule_slot`
  services (targeting a device, not an entity - 48 slots x up to 8 fields
  each is too many entities for one pump) and a new `Schedule` sensor
  exposing the currently-programmed slots as an attribute for dashboards and
  automations. `control.py`'s write-payload builder gained support for
  `binary` (multi-byte) attributes, reusing the already-confirmed
  byte-type placement rule rather than inventing a new one. Not yet
  re-confirmed against a real captured write frame the way `SwitchON`/
  `Flow`/`Frequency` were - see the "Known gaps" note below.
- **Three features mined from `jrigling/homeassistant-jebao`** (a reference
  integration for a different Jebao model, already studied for the fan
  entity pattern):
  - **DHCP-based IP recovery** - `manifest.json` now declares
    `"dhcp": [{"registered_devices": true}]`, and `config_flow.py` handles
    `async_step_dhcp`: as soon as HA's own network watcher sees a
    *registered* pump's MAC show up with a new IP anywhere on the network,
    the config entry updates and reloads immediately - no waiting for a
    read to fail first, unlike the existing rediscovery-on-failure path in
    `coordinator.py`, which stays as a fallback. Closes a gap this project
    had flagged since early on; we already had the MAC stored for the
    device-page Connections display, so this reused that.
  - **Speed and State sensors** (`sensor.py`) - Speed mirrors the fan
    entity's percentage as a proper `SensorEntity` with
    `state_class: measurement` (fan attributes alone don't get HA's
    long-term statistics/history graphing; a real sensor does), only for
    products that got a fan entity. State synthesizes several raw
    datapoints into one glanceable value - `Off`, `Feeding`,
    `Fault: Overcurrent`, `Running (经典造浪)` - for dashboards and
    automations that would otherwise need to check several entities at once.
  - **Start Feed / Cancel Feed buttons** (`button.py`) - one-shot
    `ButtonEntity`s alongside the existing `FeedSwitch`/`FeedTime`
    entities, the more semantically correct HA entity type for a momentary
    trigger (useful for automations either way, regardless of whether a
    given pump's firmware auto-clears feed mode on its own).

  All three are schema-driven like everything else in this integration -
  gated on whichever real attributes a given product actually has, verified
  against all 29 bundled schemas, not just the wavemaker.
- **Added a logo and a real integration icon.** An original pump-icon badge
  (not a copy of Jebao's actual logo/trademark artwork - just referencing
  the brand name in text, with UNOFFICIAL in red) now appears at the top
  of the README and, via `custom_components/jebao_local/brand/{icon,logo}
  .png` (HA's 2026.3+ brands-proxy convention - no manifest changes
  needed), as this integration's actual icon in HA and HACS instead of
  "icon not available". Source SVGs and a ready-to-upload GitHub
  social-preview image are in `docs/logo/` - GitHub has no API for social
  preview images, so that one still needs a manual upload (Settings →
  General → Social preview).
- **The Jebao Pump card now has a visual editor** - open a card's settings
  (pencil icon) and pick a specific pump from a dropdown instead of typing
  `dids: [...]` in YAML, for the common "one card per pump" dashboard
  layout. Also fixed a real bug this surfaced: the card only ever looked
  for a power attribute named `switchon`, but several products (mostly
  lights) name theirs plain `switch` - those pumps had a real, working
  power switch entity that the card simply never showed. Found by
  rendering the card against all 29 bundled product schemas at once
  (generated from the actual entity-dispatch rules in switch.py/number.py/
  select.py/binary_sensor.py/fan.py, not guessed) rather than just the 2
  hand-picked shapes used in earlier testing - all 29 now render correctly.
- **Fixed two real bugs found on the first live Home Assistant install**
  (thank you for the log output): (1) schema loading did blocking file I/O
  (`Path.read_text`) directly on the event loop, in both the coordinator's
  `__init__` and the config flow's `_finish` - HA's event-loop guard
  correctly flagged this. Fixed by deferring the coordinator's schema load
  to a new `async_load_schema()` (called via `hass.async_add_executor_job`
  before the first refresh) and wrapping the config flow's equivalent call
  the same way. (2) `binary_sensor.py` set `_attr_entity_category =
  "diagnostic"` (a raw string) instead of `EntityCategory.DIAGNOSTIC` -
  newer HA core validates this strictly and rejects the string, which was
  crashing every fault binary_sensor's entity registration.
- **Pumps with a speed control now get a native `fan` entity** instead of a
  separate switch + number - matches `jrigling/homeassistant-jebao`'s own
  precedent for a different Jebao model, gets a proper speed-slider UI for
  free, and (unlike `number`) `fan` entities are exposed to Google
  Assistant's smart-home API with real speed control. Applies to 13 of the
  29 bundled products - 9 with a single `Motor_Speed` attribute (clean 1:1
  fit) and the 4 wavemaker variants, where `Flow` becomes the fan's speed
  and `Frequency` (a pulse rate, not a speed) stays a separate `number`.
  `fan.py`'s `fan_attr_names()` decides per-product; `switch.py`/`number.py`
  exclude whatever a fan claims so there's no duplicate entity. The native
  card and the Control panel (`fan.jebao_<did>_fan` vs.
  `switch.jebao_<did>_switchon` + `number.jebao_<did>_flow`) both handle
  either shape automatically.
- **Native Lovelace card** (`custom:jebao-pump-card`): add it from the card
  picker with zero YAML. It discovers this integration's pumps itself (via
  HA's entity/device registries, with a fallback for older frontends) and
  only renders the controls each pump's own entities actually support -
  power, wave mode, flow, frequency, and feed mode with a live countdown
  timer. No token needed - it calls HA's own switch/select/number services
  as the logged-in user. Bundled and auto-registered by `panel.py`
  (`async_register_card`), which also injects it as a Lovelace resource on
  startup so there's no manual "Settings > Dashboards > Resources" step.
- **Fixed a real HACS-delivery bug**: the Control panel (the tank-grouping/
  settings-profile tool) originally shipped in `www/jebao/designer.html`,
  outside `custom_components/` - but HACS only ever copies
  `custom_components/`, so a HACS install would never have actually
  delivered that file. Moved it to `custom_components/jebao_local/panel/
  designer.html`, served (and given a sidebar entry where supported) by the
  same `panel.py`, so both HACS and manual installs deliver it correctly.
- **Tank dashboards**: `dashboards/jebao-dashboard.yaml` (Lovelace, pumps
  grouped into tank sections, now using the native card) and `dashboards/
  jebao-tank-scripts.yaml` (tank-wide on/off, feed mode with an auto-off
  timer).
- **Entity IDs are now stable and ASCII** (`switch.jebao_<did>_switchon`,
  etc.) instead of being derived from the vendor's often non-ASCII product
  name, which HA's slugify could mangle unpredictably. Also added English
  display names for the common pump attributes via HA's entity
  translations.
- **Device/config-entry name is now English**, not the vendor schema's raw
  Chinese product name - e.g. "Local Wavemaker (WiFi+BLE)" instead of
  "本地造浪泵_WIFI_BLE" in the config flow's "Name and assign" dialog and
  the device page. Every bundled schema JSON now carries a `name_en` field
  (cleaned up from `docs/product_catalog.json`'s catalog), with a fallback
  to the Chinese name for any schema that predates this field.
- **MAC address now shows on the device page** (Settings → Devices &
  Services → Devices → the pump → Connections), for cross-referencing
  against a router's client list when you have several identical pumps.
  `did` stays the identifier HA uses internally (unique_id, entity_ids) -
  the MAC is purely a UI convenience, previously captured during discovery
  but discarded.

## 0.1.0

Initial release.

- **Local LAN protocol implementation** (`jebao_gizwits/`) of the Gizwits
  "GAgent" WiFi protocol Jebao pumps actually speak: UDP discovery, TCP
  status reads, and writes — including the bit-packed boolean/enum write
  encoding, reverse-engineered from the vendor app's own debug logging.
  See [METHODOLOGY.md](METHODOLOGY.md) and [SPEC.md](SPEC.md) for how.
- **Home Assistant integration** (`custom_components/jebao_local/`),
  schema-driven so it isn't hardcoded to one product: config flow with LAN
  discovery or manual IP entry, `DataUpdateCoordinator`-based polling, and
  switch/select/number/binary_sensor entities generated from each device's
  datapoint schema.
- **29 bundled WiFi-capable product schemas** (wavemakers, dosing pumps,
  lights, filters, other pumps) extracted from the vendor app — see
  [docs/SUPPORTED_MODELS.md](docs/SUPPORTED_MODELS.md).
- Verified live against real hardware: discovery, status reads, numeric
  writes, and the `SwitchON` boolean write. Verified to coexist cleanly
  alongside another real HA integration (no domain/dependency conflicts).

### Known gaps

- The integration itself hasn't been exercised inside a running Home
  Assistant instance (config flow → entity creation → live update cycle) —
  only import/static checks have run so far.
- Bit-type writes other than `SwitchON` use the same confirmed encoding
  formula but haven't been individually tested against live hardware.
- Schedule programming (48 daily timer slots) is decodable but not yet
  exposed as an HA entity.
