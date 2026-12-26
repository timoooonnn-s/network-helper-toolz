# Device output I need from you

Each item here is a tool or a check that is **written but switched off**, or
not written at all, because there is no real output to build it against. The
estate's own rule is that only a real capture proves a parser, so nothing below
is guessed from documentation.

Tick one off by dropping the file into `tests/captures/<device>/` and telling
me. Nothing else is needed - no editing, no formatting.

**How to capture.** Any of these works:

```bash
nh run -d <switch> -c 'show pluggable-optical-modules detail'   # prints it
nh run -d <switch> -c 'show pluggable-optical-modules detail' -o runs/
#   -> runs/<stamp>-run-.../raw/<switch>/show_pluggable-optical-modules_detail.txt
```

or paste the terminal output into a file. The filename convention is the
command with spaces as `_` and hyphens kept: `show i-sid` becomes
`show_i-sid.txt`. If you get it wrong it still works - `CaptureRunner` reads
both spellings.

**Please keep the execution-time banner on.** It is stripped when `raw/` is
written, but for a fixture it tells me the release behaviour and the clock.

**Anonymise if you like**, the way `tests/captures/` already is. I only need
the shape, the column headers and the edge cases - never real addresses.

---

## 1. Optics / DDM — blocks a tool you asked for

| | |
|---|---|
| **Commands** | `show pluggable-optical-modules basic`<br>`show pluggable-optical-modules detail` |
| **Unblocks** | optics health: light levels and temperature, before an upgrade and when a link flaps |
| **Why I can't write it** | no parser in fabric-weft and no capture anywhere in its fixtures |

Note the command is **plural**; only the configuration command is singular.

**Before you run anything:** DDM monitoring defaults to **disabled**, and when
it is enabled **the port goes down on any alarm**. Do not switch it on against
production to produce a capture for me. If it is off estate-wide, say so and I
will drop the idea rather than ship a parser for a table nobody populates.

A capture from a switch that already has it on is what I need. If none exists,
`basic` alone from any switch with optics in it is still worth having - it tells
me whether the table is populated at all.

Also useful, and not harmful: one capture from a switch with **no** optics, so
the parser learns what empty looks like.

## 2. `show vlacp interface` — your own must-have, still half done

| | |
|---|---|
| **Command** | `show vlacp interface` |
| **Unblocks** | the VLACP half of `(v)lacp interface`, which you listed as a must-have |
| **Status** | `nh` captures it today and reports it as *captured but not parsed* |

fabric-weft has no VLACP parser and no fixture holds this command's output -
only `vlacp enable` inside a running-config, which is the configuration, not the
state. One capture from a switch where VLACP is actually running finishes the
job.

Ideally two: one port with VLACP up, one with it down or not configured.

## 3. `dir` — half of the reboot preflight

| | |
|---|---|
| **Command** | `dir` (or `ls /intflash`) |
| **Unblocks** | the free-space check in `nh preflight` |
| **Status** | reported as NOT CHECKED, so the pass does not look complete |

`nh preflight` can tell you the image is not on the box. It cannot tell you
whether a new one would fit, which is the other half of the same question, and
a full flash at 23:00 is its own kind of evening.

## 4. ERS / BOSS MAC table — `nh where` stops one hop short

| | |
|---|---|
| **Commands** | `show mac-address-table` <br> whatever your ERS boxes answer for LLDP and port state |
| **Unblocks** | `nh where` following onto the access switch that actually has the port |
| **Status** | `nh where` names the ERS switch and says it cannot read it |

Your own LLDP fixture has `access-sw-1 / Ethernet Routing Switch 5952GTS`
hanging off a VSP, so endpoints really do sit behind ERS. fabric-weft has ERS
parsers for sys-info, interfaces, MLT, LLDP and IST - but none for the
forwarding table, which is the one `nh where` needs.

**Only worth it if you decided ERS is in scope.** You said VOSS-only for health
and verify; this is the one place ERS would earn its complexity.

## 5. `show interfaces gigabitEthernet error` — lower priority

| | |
|---|---|
| **Command** | `show interfaces gigabitEthernet error` |
| **Unblocks** | an error-counter snapshot, and counter deltas in `nh diff` |

Worth a caveat before you spend time on it: Extreme's own documentation never
names a CRC field for VOSS, and on XA1400 most columns read zero (it points at
`show io nic-counters` instead). So **send the output before I write anything**
- if the columns are all zeros on your hardware, there is nothing here worth
building.

## 6. A 9.1 or 9.3 capture set — release spread

| | |
|---|---|
| **Commands** | whatever `nh snap` asks for, from one 9.1.x and one 9.3.1 switch |
| **Unblocks** | confidence that the parsers hold across the estate |

`tests/captures/` has 9.4 (lab) and 8.10 (production, six commands). The 9.1
and 9.3.1 releases in the estate are untested here, and release spread is the
single biggest source of "this command does not exist on this box".

```bash
nh snap -d <one-9.1-switch> -o runs/
#   -> runs/<stamp>-snap-/raw/<switch>/*.txt
```

That one command produces the whole set. The running-config is deliberately not
written to `raw/` - it is the one output carrying SNMP users and RADIUS keys -
so the directory is safe to hand over as-is, subject to your own anonymising.

---

## Not asking for

So you know these are decided, not forgotten:

- **Next free IP / Infoblox** - you have a separate tool.
- **Topology discovery** - netmapper does it.
- **Revert generation** - netcheat's `ncs undo` does it.
- **Config paste generation** - switch-migrator and port-preparer do it.

## Still open, and not a capture

**The I-SID environment mapping.** The infrastructure notes say 270/271 is
production and 250/251 non-production; `switch-migrator` and `port-preparer`
both say the opposite, and they disagree with each other about which variant is
legacy. `infra/conventions.yaml` carries the notes' version with
`disputed: true`, and every finding that would depend on the environment label
says so instead of asserting it. Settle it and set `disputed: false`.
