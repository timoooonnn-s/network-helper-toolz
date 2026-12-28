# telltale

*A telltale is the strand of yarn on a sail that shows what the wind is
doing: it changes nothing, it only shows you.*

**Helper tools for the daily work of a network engineer on an Extreme Fabric
Engine estate.** One CLI, `tt`, a tool per subcommand, one shared core.

**Only `show` commands are ever sent.** No tool here changes a device, and that
promise is not a word list in this repository - every command goes through
[fabric-weft](../fabric-engine-parser)'s read-only guard, which refuses
anything that is not a single read-only command *before* it is sent. `--dry-run`
prints the exact list a run would send, session setup included, for a change
board.

Python ≥ 3.11 · standard library + PyYAML + fabric-weft · netmiko only for a
live read · tested against real captures, offline

**Comparing two states is two commands.** Nothing to write, no file to edit:

```bash
tt snap --site dc1 --label pre      # before
#   ... the change happens ...
tt diff pre --now --site dc1        # after: what the switches now say differently
```

`tt snap` prints that second line for you, with your own selection filled in.
`pre` is the label you gave it - no run path to go and find.

The rest, as you need them:

```bash
tt health    --site dc1                 # what is already broken, before you touch anything
tt preflight --site dc1 --to 9.4.2.0    # can these be rebooted right now
tt where     --site dc1 10.7.35.10      # which switch and port is that on
tt where     --site dc1 -f macs.txt     # ... or forty of them
tt dns -f hosts.txt                     # resolve a list
tt run --site dc1 -c 'show mlt' --parse # one show command, one table
```

Only when the ticket promised something specific, and you want it asserted
line by line, do you need the four-step form:

```bash
tt snap   --site dc1 --label pre
tt expect --from runs/<run>/snapshot.json -o expected.yaml
#   ... edit the handful of lines the ticket changes ...
tt verify --site dc1 --expect expected.yaml
```

The difference: `tt diff` tells you **what changed**; `tt verify` tells you
**whether what the ticket said would happen did**. The first needs nothing
declared, the second needs you to declare it.

---

## What is in here

| Tool | The question it answers |
|---|---|
| **`tt health`** | Is anything already broken on these switches? Run before a big change or a software upgrade, so the change does not get blamed for what was already wrong. Needs no expectation file. |
| **`tt snap`** | What did these switches look like just now? Fabric Engine has no configuration rollback, so this capture **is** the rollback reference - and it is what an expectation is seeded from. |
| **`tt expect`** | Turn a snapshot into a commented YAML expectation that says what is already true, for you to edit. |
| **`tt verify`** | Did the change produce the state the ticket promised? Pass, fail or incomplete per assertion, with the command each finding came from. The **read** step of generate / read / apply. |
| **`tt diff`** | What changed between two snapshots, with nothing declared. Drift detection, and the quickest post-change check because no expectation has to be written. `--now` re-reads the switches and compares. |
| **`tt preflight`** | Can **this** node be rebooted right now? Not the same question as whether the fabric is healthy, and the difference is where upgrade nights go wrong. |
| **`tt where`** | Which switch and which port is this MAC, IP or hostname on? |
| **`tt dns`** | Resolve a lot of names or addresses, taking the list from a file, a pipe, the command line, a CIDR, or the inventory. |
| **`tt run`** | Send one read-only show command to many switches, optionally parsed into a single table you can sort, filter and export. |

**[docs/commands.md](docs/commands.md) documents every command with real
example output** - produced by replaying the repository's own captures, so you
can reproduce any of it from a clone with no switches and no network.

### What it can actually do

| | |
|---|---|
| **Find what is already broken** | IS-IS adjacencies, port oper state against admin state, MLT and SMLT membership, vIST, I-SID consistency, L3 and gateway state - with no baseline and no expectation file |
| **Say whether a reboot is safe** | Which services have a second path and which do not. Catches an MLT configured as SMLT but *running* as `norm`, which is the one a human reading `show mlt` misses |
| **Keep the evidence** | A timestamped run directory per run: summary, log, parsed facts, and every switch's verbatim output. `show running-config` deliberately excluded, because it carries SNMP and RADIUS secrets |
| **Compare two points in time** | Parsed facts, not text - so the execution-time banner, uptimes and counters are not in the comparison. `--now` re-reads the switches and compares against a stored snapshot |
| **Assert what a ticket promised** | Seeded from a snapshot so you edit rather than write, then checked line by line with the command each finding came from |
| **Locate an end device** | MAC, IP or hostname, in any spelling, one or forty. Places every sighting, never reports a direction as a location, and follows a direction to the one switch it names |
| **Ask many switches one question** | Any read-only show command, optionally parsed into one table you can filter by row and export as CSV or JSON |
| **Resolve names in bulk** | From arguments, a file, a pipe, a CIDR or the inventory itself, forward or reverse |
| **Select switches by anything** | Name, glob, site, role, group, platform, or any column or `data:` key you put in the inventory - `--where upgrade_group=wave-2` needs no code change |
| **Run with no network at all** | Replay saved captures with `--offline`, or print the exact commands a run would send with `--dry-run` |

### What it will not do

| | |
|---|---|
| **Change anything** | Not a word list - every command goes through fabric-weft's read-only guard before it is sent |
| **Guess** | A command with no parser, an unreachable switch or a missing feature becomes `INCOMPLETE`, never a pass |
| **Correct an I-SID** | A numbering-convention breach is reported, never normalised - genuine exceptions exist |
| **Read an ERS forwarding table** | No parser yet, so `tt where` names the ERS switch and says it cannot read it |

### `tt where`, and why it is not just grep

A MAC appears in the forwarding table of nearly every switch in its service,
and all but one of those rows is the switch telling you **which way it
forwards**, not where the device is. Reading a MAC table and believing the
first hit is how you end up at the wrong patch panel. So every sighting is
placed, and only `edge` - a front port with nothing switch-like behind it -
means the device is there. Everything else is reported as a direction **and
names the next place to look**. When that place is a switch in the inventory, `tt where`
reads it, and only it: one switch per hop, at most three hops and ten extra
switches by default. The fabric has already named the switch, so nothing is
swept.

In a DvR estate an IP is resolved through `show dvr host-entries` before ARP,
because only the Controllers route and an edge switch has no ARP table.
Normally one node per domain is enough, and then only that node's host table
is read. When it is not, the answer is `INCOMPLETE` rather than `NOT FOUND` -
an empty answer from one DvR node reads exactly like "no such host". A MAC is
looked up in DvR as well, and with no DvR node in the selection, one switch of
the inventory's Controller role is asked.

Full detail, with real output for every case:
**[docs/commands.md#tt-where](docs/commands.md#tt-where)**.

---

## Install

```bash
python3.11 -m venv .venv && . .venv/bin/activate
pip install -e ../fabric-engine-parser          # or from the internal mirror
pip install -e '.[live]'                        # '.[dev]' to work on it
```

`[live]` pulls netmiko and paramiko, and is needed only to read a real switch.
Replaying a saved capture - which is how the whole test suite runs - needs
neither.

> **Note on the dependency name.** `pyproject.toml` asks for `fabric-weft`, and
> that name on PyPI is not yours. On a host with an index configured, install it
> from the checkout or the internal mirror explicitly, not by letting pip
> resolve the name.

---

## The flow this is built around

Changes here are prepared days early, during the approval period, and applied by
a human inside the window. So the deliverable is a reviewable artefact, not a
push.

```
      BEFORE                          AFTER THE PASTE
  ┌─────────────┐                    ┌──────────────┐
  │ tt health   │ already broken?    │ tt verify    │ did it do what
  └─────────────┘                    └──────────────┘ the ticket said?
  ┌─────────────┐   ┌────────────┐          ▲
  │ tt snap     │──▶│ tt expect  │──edit────┘
  └─────────────┘   └────────────┘
   the rollback      the draft that says
   reference         what is true today
```

### Why seed-then-edit

Nobody hand-writes the expected state of a 48-port switch, and a tool that asks
them to gets an under-specified file that passes everything. So `tt expect`
writes a draft that already says what is true, with a comment on every section
saying where it came from:

```yaml
    # Ports: the admin-up ports as the snapshot found them (26 of 26).
    # A port the change is supposed to bring up is 'oper: down' here - edit it.
    ports:
      "1/1": {admin: up, oper: up}
      "1/8": {admin: up, oper: down}
    # LLDP: who is on each port. This is the re-patch check - if a cable
    # came back in the wrong socket, this is the line that says so.
    lldp:
      "1/1": {system_name: fe-02, remote_port: "1/1"}
```

You change the lines the ticket changes and delete what it does not care about.
**The diff of that file against the seed is a precise statement of intent** a
reviewer can read.

See [docs/expectation.md](docs/expectation.md) for every key.

> `tt run` has both `--where` (which switches to read) and `--row-where`
> (which rows of the table to keep). Same word, different object, so they are
> spelled differently on purpose.

---

## What it checks

| Group | What it proves |
|---|---|
| `system` | Release is what you expect, and the switch has not rebooted since the snapshot |
| `ports` | Admin and operational state, and the port name. A down port's finding carries who last changed it and when |
| `lacp` | Aggregating, and the **partner's system MAC** - which changes if the port was patched to a different switch |
| `mlt` | Members, name, operational state, aggregation. vIST and SMLT |
| `lldp` | Who is on each port and which of their ports it is - the re-patch check |
| `isis` | Every adjacency UP, and the specific neighbour on a given port |
| `isid` | The service exists, carries the right VLAN, is bound to the right ports, and has MACs learned on it |
| `l3` | The gateway exists, is up, is in the right VRF, and the addresses that matter still resolve in ARP |
| `fabric` | The service is **advertised into IS-IS**, not merely configured locally. Nickname |

`tt preflight` asks a different question from all of these: not "is this
correct" but **"if this switch stopped forwarding in the next minute, what has
no second path?"** A fabric in perfect health still loses a service when you
reboot the only node carrying it. It reports the pending-commit state, whether
the release you intend to boot is actually on the box, an SMLT whose peer is
not there (a single leg wearing two names), a node with too few adjacencies to
survive being a cut point, a service no other selected node advertises, and a
count of the access ports that go dark because they are not in an MLT. Nothing
it reports is a reason not to proceed - it is the list of what you accept when
you do, which is what a change board actually asks for.

`tt health` adds rules that need **more than one switch in front of them**, and
that a per-device tool structurally cannot find:

- a **release spread** across the selected switches, named per switch, before an upgrade meets it
- a **duplicate SPBM nickname** - it breaks forwarding and looks consistent from any single node
- a service **advertised by one node that no other node has discovered**: configured, and not reaching the fabric
- **LLDP and IS-IS disagreeing** about who is on the same port - one view is stale
- a **pending software commit** that will reboot the switch onto the previous release when its timer expires

---

## Three rules it will not bend

**A check that could not run is `SKIP`, and never `PASS`.** If the release does
not have the command, or the account was refused it, nothing was proved. Rolling
a skip into a pass is the commonest flaw in tools of this kind, so the verdict
is three-valued:

| Verdict | Exit | Meaning |
|---|---|---|
| `PASS` | 0 | Everything asserted was checked and held |
| `FAIL` | 1 | Something contradicted the expectation, or a switch could not be read |
| `INCOMPLETE` | 2 | Nothing contradicted it, and some checks did not run |

`--allow-skips` turns `INCOMPLETE` into `PASS`, and the report always says it
was set.

**A missing subject is `FAIL`, not a skip.** A port in the expectation that the
switch does not list at all is news: wrong device, wrong slot, or a card that
did not come back.

**A misspelled key is an error.** `opr: up` would otherwise assert nothing and
report a cheerful pass, which is the most dangerous thing a verification tool
can do.

---

## Output

Every run leaves a directory, because the terminal is gone by morning and the
change record is not:

```
runs/2026-12-26T2231Z-verify-CHG0012345/
    run.log        every command sent, in order, with timings
    report.txt     exactly what the terminal showed
    report.md      paste-ready evidence for the change record
    result.json    findings, machine-readable
    snapshot.json  the state this run read
    raw/<device>/<command>.txt
```

`raw/` is the evidence and the rest is interpretation - a parser that improves
next month must not retroactively change what the switch said. The
running-config is never written there: it is the one output that carries SNMP
users and RADIUS keys.

**The execution-time banner is stripped from `raw/`.** Fabric Engine prefixes
every command with three lines whose only content is a clock - the one line
guaranteed to differ between two captures and the one line that says nothing
about the switch. It is removed when `raw/` is written, so `diff`, `vimdiff`
and whatever else is to hand are useful on a run directory without being told
to ignore anything. `--raw-verbatim` keeps it. The time is still recoverable
in code (`rawtext.banner_time`): `run.log` records when *we* asked, and those
two disagreeing is how a wrong switch clock shows up.

`--no-log` skips the directory entirely.

---

## The inventory, and picking switches out of it

Device lists are resolved from the inventory, never typed by hand for a real
change. The Nornir `hosts.yaml` shape is read as it is, so nothing has to be
rewritten:

```yaml
dc1-s1-01:
  hostname: 10.1.1.1
  platform: extreme_vsp
  groups: [fabric, core, wave-2]
  data: {site: dc1, role: bcb, release: 9.4.2, upgrade_group: wave-2, rack: A11}
```

A native `devices:` mapping and voss-audit's CSV are also read.

| | |
|---|---|
| `-d NAME` / `-d 'dc1-*'` | one name or a glob, repeatable |
| `-d @hosts.txt` | the list from the file you reviewed, one per line, `#` comments fine |
| `--site` `--role` `--group` `--platform` | the named columns, each repeatable |
| `--where KEY=VALUE` | **any** column or `data:` key, globs allowed, repeatable |
| `--exclude GLOB` | drop these by name; applied last and always wins |
| `--list` | print what the selection resolves to and stop, touching nothing |

**Upgrade groups need no new flag.** Put `upgrade_group: wave-2` in `data:`
(or `wave-2` in `groups:`) and it is filterable the same day:

```bash
tt preflight --where upgrade_group=wave-2 --list     # check the set first
tt preflight --where upgrade_group=wave-2 --to 9.4.2.0
tt preflight --group wave-2 --exclude 'dc1-s1-07'    # minus the one already done
tt health --where 'rack=A*' --where maintenance_window=sat-2200
```

Filters of different kinds are ANDed and values within one kind are ORed, so
`-d a -d b --site dc1` means "(a or b) and in dc1". A filter that matches
nothing **raises**, rather than returning an empty run that would report a
cheerful zero failures - and so does a `--where` key no device has, which
names the keys that do exist.

`--list` exists because checking a filter should never need a run that reads
devices to find out it was wrong.

Credentials come from the environment (`TT_USERNAME` / `TT_PASSWORD`, the older
`NH_*` names, and the `FE_*`, `SM_*`, `VOSS_*` names the other tools here already use) or are asked
for. They are never read from a file in the repository and never written to one.

---

## Running it offline

Every tool replays a saved capture directory, which is how the test suite runs
and how you can try any of this with no device anywhere:

```bash
tt health -i examples/lab-inventory.yaml --offline tests/captures --site lab
tt run    -i examples/lab-inventory.yaml --offline tests/captures --site lab \
          -c 'show isis adjacencies' --parse --field port,state,host_name
```

`tests/captures/` holds real output from a four-node GNS3 fabric and one
production 8.10 switch. The 8.10 box is there on purpose: only six commands were
ever captured from it, so it is the release-spread case, and the suite asserts
that its gaps are reported as skips rather than as passes.

---

## Known gaps, stated rather than hidden

Everything blocked on a real device capture is listed in
**[docs/captures-wanted.md](docs/captures-wanted.md)**, with the exact command
and why it matters. The short version:

**Optical light levels and temperature are not read.** The DDM *configuration*
is - `tt health` reports the factory state where traps are enabled and
monitoring is off, so nothing is actually watching the optics - but the
per-port readings are not. `show pluggable-optical-modules basic`, `detail`,
`temperature` and `voltage` have no parser: every capture of them is from the
Digital Twin, which has no optics fitted, so three give a real header with zero
rows and `detail` gives nothing. The headers are known and the row shape is
not, and those are the numbers somebody uses to decide whether a link is dying.
One `basic` and one `detail` from a switch with optics in it closes this; see
[docs/captures-wanted.md](docs/captures-wanted.md). Worth knowing before you
enable DDM: monitoring defaults to **disabled**, and when enabled **the port
goes down on any alarm**, so do not switch it on against production just to
produce a capture.

**ERS / BOSS is not checked.** fabric-weft reads it through differently named
parsers that are deliberately outside the command map, so an ERS node needs its
own command table and its own checks. `tt health` and `tt verify` skip non-VOSS
devices loudly rather than half-running the Fabric Engine rules against them.

**The I-SID environment mapping is disputed.** The infrastructure notes say
270/271 is production and 250/251 non-production; `switch-migrator` and
`port-preparer` both say the opposite. They also disagree about which variant is
legacy. Until it is settled, `infra/conventions.yaml` carries the notes' version
with `disputed: true`, and every finding that would depend on the environment
label says so instead of asserting it. **Settle it and set `disputed: false`.**

**`fabric-weft` reads and writes captures under two different names.** Its
`tools/capture.py` keeps hyphens (`show_sys-info.txt`) and its `command_slug()`
collapses them (`show_sys_info.txt`), so a stock `OfflineRunner` cannot replay
that repository's own fixtures for `show i-sid`, `show virtual-ist`,
`show sys-info` or `show isis spbm i-sid all`. `CaptureRunner` here reads both
spellings; remove it once the library settles on one.

---

## Design rules

- **Read-only is enforced in one place**, by the library, not by a word list here.
- **Per-device isolation.** One unreachable switch is reported and never stops the others.
- **A rejection is data, not a crash**, and never retried: the answer will not change, and a retry hides a real release or privilege finding behind latency.
- **Conventions are data, not code** (`infra/conventions.yaml`), so they cannot drift from reality - and they are **reported, never corrected**. Never renumber an existing I-SID to make it conform.
- **Parallelism is cautious by default.** These runs happen under a named account against production, and looking like a burst to a RADIUS server is its own outage.
- **No ANSI colour anywhere.** Every report goes to a file as well as a screen.

---

## Getting it onto the RHEL host

The production runtime has no internet and an internal mirror that does not
carry fabric-weft, so `pip install -e` is not available where the suite is
actually needed. Each repository packs **itself** into one self-extracting
ASCII file, and they are built separately:

```bash
cd ../fabric-engine-parser && python3 tools/make-bundle.py   # the parser
cd ../telltale && python3 tools/make-bundle.py   # this suite
# -> dist/fabric-engine-parser-bundle-<version>.py
# -> dist/telltale-bundle-<version>.py
```

Copy both over, into the same directory, and run each. They unpack into two
folders side by side, which is also where the install points:

```
/srv/
  fabric-engine-parser/        <- the library, its own bundle, its own version
  telltale/                    <- this suite
    .venv/                     pip install -e ../fabric-engine-parser -e '.[live]'
```

**Why two files and not one.** Until 2026-12-28 this bundle carried the parser
in `vendor/fabric-weft/`. That meant installing *this* suite decided, for the
whole host, which parser every other tool reading the library got - and a site
that already had a newer fabric-weft would be stepped on by whichever copy
happened to be vendored here. The library is now shipped by the library, and
this bundle only **states** what it needs: the requirement comes from
`pyproject.toml`, so it cannot drift from what `pip install` will accept, and
the unpacker prints where it looked for the folder, which version it found, and
what to unpack when it is missing or too old.

Updating from an older, vendored bundle removes `vendor/` (the manifest says
this version no longer has it) and says so: the `.venv` installed the library
from there, so the pip step has to run again - against the sibling folder this
time.

Both bundles never touch the site's own files - `runs/`, `snapshots/`,
inventories, `.venv`, `.git` - so they are also the way to update, and each
carries a SHA-256 so a damaged attachment is caught before anything is written.
Unpacking needs Python 3.8 and nothing else.

Adapted from `pre-migration-checker`, which solved this first. One change kept
from then: an untracked `.py` that would be left out while the code importing it
is packed is an **error**, not a warning - it otherwise produces a bundle that
unpacks cleanly and dies on `ImportError` at the target.

## Development

```bash
pip install -e '.[dev]'
python -m pytest        # 510 tests, fully offline, no SSH stack needed
ruff check . && ruff format --check .
mypy                    # strict on src/
```
