# Device output I need from you

**Updated 2026-12-28**, after the fabric-dojo `dvr4` lab was rebuilt to its full
design. Several items below are now **done** from the lab; what is left is what
the lab physically cannot produce. Three things I had written here were
**wrong**, and are corrected in place.

**If you only read one section, read the next one** - it is the whole ask as two
blocks you can paste into a switch.

Each item here is a tool or a check that is **written but switched off**, or
not written at all, because there is no real output to build it against. The
estate's own rule is that only a real capture proves a parser, so nothing below
is guessed from documentation.

Tick one off by dropping the file into `tests/captures/<device>/` and telling
me. Nothing else is needed - no editing, no formatting.

**How to capture.** Any of these works:

```bash
tt run -d <switch> -c 'show pluggable-optical-modules detail'   # prints it
tt run -d <switch> -c 'show pluggable-optical-modules detail' -o runs/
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

## The five-minute version — paste this

**Added 2026-12-28.** Everything below this section is the reasoning; this is
the part to act on. Two blocks, both **read-only** - every line is a `show`,
nothing is configured, and `show running-config` is deliberately not here
(it carries SNMP users and RADIUS keys, which is why `tt` keeps it off disk).

Run `terminal more disable` first or the output paginates and you will be
pressing space all afternoon.

### On any production switch with optics fitted

The single most useful capture in this file. It unblocks **four parsers** at
once, it needs no particular state, and the lab physically cannot stand in for
it: the GNS3 Digital Twin has no pluggable hardware, so every capture of these
gives a real header and not one row. The header is known. The row shape is not -
and a row parser written against no row would mis-read the very numbers
somebody uses to decide whether a link is dying.

```text
terminal more disable
show pluggable-optical-modules config
show pluggable-optical-modules basic
show pluggable-optical-modules detail
show pluggable-optical-modules temperature
show pluggable-optical-modules voltage
```

`config` is already parsed and is here for one reason: if the temperature and
voltage tables come back empty, it says whether `ddm-monitor` is disabled, which
would explain it. `basic` and `detail` list what is physically in the cage and
do not depend on that setting, so even a box with monitoring off is worth the
paste.

### On one DvR Controller in a real, paired domain

Only useful from a domain that actually distributes. Every DvR capture the
project has comes from the fabric-dojo lab, where the Digital Twin does not
distribute DvR state - `show dvr members` says `1 out of 4` on every node,
forever. That is not a configuration anybody can fix in the lab.

```text
terminal more disable
show dvr
show dvr members
show dvr backbone-members
show dvr interfaces
show dvr routes
show dvr host-entries
show dvr backbone-entries
show dvr database
```

Worth one extra line if the domain spans areas or has a BCB between its
Controllers, because that is where the interesting rows live:

```text
show dvr backbone-entries
show dvr host-entries
```

...from a **second** Controller, ideally one in another area. A node that
relays rather than owns is what produces an `ADV-CONTROLLER` that is not the
`NEXT HOP`, and no capture anywhere has one.

### For `tt where` following a direction (added 2026-12-28)

`tt where` now reads the switch a MAC table points at, one per hop. Three
things about that are unproven, and each is one paste away.

**1. The filtered forms, so a hop does not pull a whole table.** Every hop
reads the full `show vlan mac-address-entry` and `show i-sid
mac-address-entry`. On `gx-11-s74-wa` the I-SID table alone is 12,000 lines,
for one MAC. VOSS can filter both by MAC, but I have not seen the exact syntax
or the output, so nothing uses them. The `?` lines print the switch's own help,
which settles the spelling. Use one MAC that is in the table and one that is
not:

```text
terminal more disable
show vlan mac-address-entry ?
show i-sid mac-address-entry ?
show dvr host-entries ?
show vlan mac-address-entry mac <a MAC that is there>
show vlan mac-address-entry mac <a MAC that is not>
show i-sid mac-address-entry mac <a MAC that is there>
show i-sid mac-address-entry mac <a MAC that is not>
```

If the `?` output shows another spelling, use that one instead and say so. For
`show dvr host-entries`, `ipv4 <address>` was used by hand on the lab on
2026-12-26 but never saved. That one, and a MAC filter if `?` lists one, from
any DvR Controller.

**2. A real production two-hop chase.** The repository's only two-hop case is
the dojo fabric4 pair, two lab switches next to each other. One `tt where` from
production is enough to capture both ends, because a live run writes every
switch it reads to `raw/`, the followed one included:

```bash
tt where -d gx-11-s74-wa <the notebook's MAC> -o runs/
#   -> runs/<stamp>-where-.../raw/gx-11-s74-wa/  and  raw/<the BEB it followed to>/
```

Send back the whole run directory. If it says `not followed: no inventory
device is named ...`, that is the answer to a question too: it means your
inventory names differ from the switches' system names, and the fix is the
`sysname:` key that line suggests. Say whether it did.

**3. The vIST peer's name.** In `gx-11-s74-wa`'s I-SID table, every
`IST_PEER` row has an empty `DEST-SYSNAME`, so a MAC seen only on the peer's
leg names no switch, and `tt where` cannot follow it. `show virtual-ist` gives
the peer's address on the vIST VLAN, not its management address. From the same
switch:

```text
show virtual-ist
show isis adjacencies
show lldp neighbor
```

That shows whether anything a switch prints links its vIST peer to a name the
inventory knows.

### Sending it back

One terminal log of the whole session is fine - do not split it by hand. The
switch prints its `Command Execution Time` banner before each answer and the
echoed command sits just above it, which is enough for me to cut it up. Drop it
anywhere in the repo, or paste it, and say which box it came from (platform and
release, roughly - `show sys-info` or the banner covers it).

**If you anonymise, keep the widths.** Replace characters with the same number
of characters. Do not mask digits with `**` or shorten a hostname: every column
after it shifts, and the column positions are the entire payload - the values
are not. `tests/fixtures/prod-vsp7400-dvr-controller-9.1/` in `fabric-weft` is
a capture that arrived masked that way; its header is real and all of its rows
had to be reconstructed, which makes it evidence of a header and nothing else.

### What this would turn on

| Capture | What stops being guesswork |
|---|---|
| the optics block | four parsers, and the optics health check you asked for - light levels and temperature before an upgrade and when a link flaps |
| `show dvr backbone-entries` with `ADV-CONTROLLER` ≠ `NEXT HOP` | `tt where` naming the node that **learned** a host rather than the path to it. Covered today only by `tests/reconstructed/` |
| `show dvr host-entries` with `Remote:` > 0 | the rule that only `NEXT HOP` == the answering node means a real access port. Written from documentation and a reconstruction |
| `show dvr members` reading `<n> out of <n>` | `tt where` reading one switch and stopping, instead of asking every node. Only the failing form has ever been seen |
| `show vlan/i-sid mac-address-entry mac <mac>` | a followed hop reading one row instead of the whole table |
| one live `tt where` run that followed a hop | the first production two-hop fixture, and whether `sysname:` is needed in your inventory at all |
| `show virtual-ist` next to an I-SID table with `IST_PEER` rows | following a MAC seen only on the vIST peer's leg |
| `show dvr routes` with a `TYPE` of `E` or `R` | the two row types the legend documents and no capture has ever produced |
| an `enable` DvR interface whose subnet is missing from `show dvr routes` | brings back a comparison this suite deliberately does not have - see the DvR section at the end of this file |

---

## 1. Optics / DDM — blocks a tool you asked for

| | |
|---|---|
| **Commands** | `show pluggable-optical-modules basic`<br>`show pluggable-optical-modules detail` |
| **Unblocks** | optics health: light levels and temperature, before an upgrade and when a link flaps |
| **Why I can't write it** | no parser in fabric-weft and no capture anywhere in its fixtures |

Note the command is **plural**; only the configuration command is singular.

**Correction to what I told you.** I said enabling DDM takes a port down on any
alarm. That is wrong, and it matters because it is the reason you would not
enable it. The switch itself shows these as **two separate settings**, both off
by default:

```
ddm-monitor          : disabled      <- reads the optics at all
ddm-monitor-interval : 5
ddm-traps-send       : enabled
ddm-alarm-portdown   : disabled      <- THIS is the one that downs a port
```

So `ddm-monitor` on its own reads light levels and sends traps. Taking a port
down needs `ddm-alarm-portdown` as well, which is off. Enabling monitoring is
therefore much safer than I made it sound - but it is still your call and still
a production change, so I am not asking you to make it for a fixture.

**What the lab settled.** All five `show pluggable-optical-modules` forms exist
and answer on 9.4; `config` returns the block above and is parseable. But
`basic`, `temperature` and `voltage` return a **real header and no rows**, and
`detail` returns nothing at all: the GNS3 Digital Twin has no pluggable
hardware. The headers are captured (`fe-9.4-gns3-dojo-fabric4-*`), so the
column layout is known.

**What is still needed, and only from production:** one `basic` and one
`detail` from a switch with optics in it. Rows that do not exist cannot prove a
row parser, so until then there is a parser for `config` and none for the
others. A switch with DDM off still prints `basic` with vendor and part number,
so even that is worth having - it does not need DDM enabled at all.

## 2. `show vlacp interface` — DONE, from the lab

| | |
|---|---|
| **Command** | `show vlacp interface` |
| **Unblocks** | the VLACP half of `(v)lacp interface`, which you listed as a must-have |
| **Status** | Parsed, and read by `tt health`, `tt snap` and `tt diff` |

Done on 2026-12-26. I enabled VLACP by hand on the core link 1/1 of fe-01/fe-02
in the lab, so the fixture carries a `true/true/UP` row against 25 disabled
ones, and wrote the parser against it.

The capture paid for itself immediately: **this command prints two tables**,
`VLACP Information` and `VLACP Flap Detect Information`, keyed by the same
ports. A parser reading every row would have interleaved them - the flap
table's `1/1` overwriting the state table's - and produced records that parse,
validate and lie. No amount of documentation would have shown that.

Nothing further needed, unless a production switch prints a different shape.

Wired into `tt` on 2026-12-27, which was its own small lesson: the parser
landed a day before anything read it, and the note saying the command was
*captured but not parsed* outlived the parser in three files. For a day `tt`
sent the command on every run and threw the answer away.

## 3. `dir` — captured, parser still to write

| | |
|---|---|
| **Command** | `dir` (or `ls /intflash`) |
| **Unblocks** | the free-space check in `tt preflight` |
| **Status** | reported as NOT CHECKED, so the pass does not look complete |

`tt preflight` can tell you the image is not on the box. It cannot tell you
whether a new one would fit, which is the other half of the same question, and
a full flash at 23:00 is its own kind of evening.

**Captured from the lab.** `dir` works and ends with exactly what the check
needs:

```
total: 6260543488 	used: 200208384 	free: 6060335104 	bytes
```

So this is now on me, not on you: the capture exists and the parser and check
are mine to write.

## 4. ERS / BOSS MAC table — `tt where` stops one hop short

| | |
|---|---|
| **Commands** | `show mac-address-table` <br> whatever your ERS boxes answer for LLDP and port state |
| **Unblocks** | `tt where` following onto the access switch that actually has the port |
| **Status** | `tt where` names the ERS switch and says it cannot read it |

Your own LLDP fixture has `access-sw-1 / Ethernet Routing Switch 5952GTS`
hanging off a VSP, so endpoints really do sit behind ERS. fabric-weft has ERS
parsers for sys-info, interfaces, MLT, LLDP and IST - but none for the
forwarding table, which is the one `tt where` needs.

**Only worth it if you decided ERS is in scope.** You said VOSS-only for health
and verify; this is the one place ERS would earn its complexity.

## 5. `show interfaces gigabitEthernet error` — captured; my caveat was wrong

| | |
|---|---|
| **Command** | `show interfaces gigabitEthernet error` |
| **Unblocks** | an error-counter snapshot, and counter deltas in `tt diff` |

**Correction.** I said Extreme's documentation names no CRC field for VOSS.
The switch names it plainly - it is just not called CRC:

```
PORT     ERROR   ERROR   FRAMES  TOO     LINK    CARRIER CARRIER SQETEST IN      RATE-LIMIT
NUM      ALIGN   FCS     LONG    SHORT   FAILURE SENSE   ERRORS  ERRORS  DISCARD DROP-COUNTER
```

`ERROR FCS` **is** the CRC counter; FCS and CRC are the same field under two
names. So the command is worth parsing after all.

Every column reads zero in the lab, which is expected - the Digital Twin has no
real PHY - but zeros are valid values and the shape is confirmed, so the parser
can be written and tested now. What the lab cannot tell me is whether these
counters actually move on your hardware. If you ever have a link you suspect,
that capture would be the proof.

## 6. A 9.1 or 9.3 capture set — release spread

| | |
|---|---|
| **Commands** | whatever `tt snap` asks for, from one 9.1.x and one 9.3.1 switch |
| **Unblocks** | confidence that the parsers hold across the estate |

`tests/captures/` has 9.4 (lab) and 8.10 (production, six commands). The 9.1
and 9.3.1 releases in the estate are untested here, and release spread is the
single biggest source of "this command does not exist on this box".

The lab added a **platform** rather than a release: 9.4.0.0 on a 5520-24T,
where the parsers had only ever seen VSP 72xx/74xx. All 96 captures parsed with
zero skipped lines, which is the best evidence so far that the parsers are not
quietly platform-specific. 9.1 and 9.3.1 are still open.

```bash
tt snap -d <one-9.1-switch> -o runs/
#   -> runs/<stamp>-snap-/raw/<switch>/*.txt
```

That one command produces the whole set. The running-config is deliberately not
written to `raw/` - it is the one output carrying SNMP users and RADIUS keys -
so the directory is safe to hand over as-is, subject to your own anonymising.

---

## What the lab can and cannot stand in for

Worth writing down so neither of us asks it twice. The dojo lab is the GNS3
**Digital Twin** image, and its own README is blunt about the limit: no real
forwarding hardware, so no optics, no CRC errors, no duplex. Confirmed:

| | The lab | Production still needed |
|---|---|---|
| Command exists, exact spelling, column layout | yes | no |
| Table shapes, two-table commands, empty-table behaviour | yes | no |
| Counters that only move on real silicon (FCS, optics light levels) | **no** | yes |
| Pluggable module inventory (vendor, part number, SKU) | **no** | yes |
| Platform coverage (5520 added) | yes | for 7xxx/XA |
| Release coverage | 9.4.0.0 only | 8.x, 9.1, 9.3.1 |

The practical rule: the lab proves **how output is shaped**, production proves
**what the numbers do**.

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


## From a working DvR domain (added 2026-12-26, highest value)

Every DvR capture in `fabric-weft` comes from the fabric-dojo lab, whose domain
never paired - `show dvr members` says `1 out of 4` on every node and
`show dvr host-entries` says `Remote: 0 out of 0`. The lab was rebuilt to its
full design on 2026-12-28, which closed the easy half of this list (four routed
VSNs on each Controller, real `DYNAMIC` host rows on real UNI ports, a DvR
interface in a VRF so `VRFID` and `L3VSN ISID` finally differ, and the first
capture of a Leaf anywhere). **Everything still asked for below needs a domain
that distributes, which the GNS3 Digital Twin does not do** - it is not a
configuration that can be fixed in the lab. So there is no real output
anywhere of DvR actually *working*, and the healthy case is currently covered by
reconstructed files in `tests/reconstructed/`.

**The lab cannot be made to pair, so this cannot be fixed here.** Everything the
documentation requires was verified present on 2026-12-26 - IS-IS up on every
link, IP Shortcuts working, both DvR I-SIDs advertised and learned by every
peer, multicast trees built, roles and domain IDs correct - and a Controller
rebooted into an already-converged fabric still reported `1 out of 4`. Extreme's
community answer names DvR as one of the features using special L2VSN
control-plane distribution that the virtual image does not support. These
captures are therefore the only way to close the gap.

From **one Controller in a paired production domain**, ideally one that is not
the node owning the host:

```
show dvr members
show dvr host-entries
show dvr backbone-members
show dvr backbone-entries
show dvr routes
```

What is needed from them, and why:

| | |
|---|---|
| `show dvr members` with `<n> out of <n>` | the signal that one node can answer for the domain, so `tt where` reads one switch and stops. Currently only the failing form has ever been seen |
| `show dvr host-entries` with `Remote:` greater than zero | a real **distributed** row. This is the one that matters: a peer's host is `DYNAMIC` too, and its `PORT` is this node's own uplink. The rule that only `NEXT HOP == the answering node` means a real port is written from the documentation and a reconstruction, not from output |
| A row whose `NEXT HOP` is some other node | to confirm the spelling of the name, which `tt where` compares against |
| `show dvr backbone-entries` with an `ADV-CONTROLLER` that is NOT the `NEXT HOP` | the one case that column exists for: an entry relayed through a backbone node. Both real captures name the answering node in both columns, so the difference - which is what stops `tt where` sending someone to a BCB with no host on it - is covered only by `tests/reconstructed/` |
| `show dvr routes` with a `TYPE` of `E` or `R` | the legend documents Ecmp and Redistributed routes and no capture has ever produced either - every row anywhere prints `-`. A Controller with redistribution on would settle what those rows look like |
| `show dvr interfaces` and `show dvr routes` that DISAGREE on an **enabled** interface | settled for the lab on 2026-12-28 and worth re-asking of production. A dead access port does not withdraw a route, removing the VLAN's I-SID is refused, and turning IP Shortcuts off empties both tables at once - the two only diverge when the gateways are administratively disabled, and then the interfaces read `disable`. If a production Controller ever lists an interface as `enable` whose subnet is missing from its routes, that capture brings back a check this suite deliberately does not have |

Also useful, if a Leaf is reachable: the same three from a **Leaf**, to confirm
whether a Leaf holds the domain's entries or only a path to its Controllers.
Nothing here has ever been read from a working Leaf.

Please keep real hostnames and addresses out of them, as everywhere else - the
column positions are what matter, not the values.
