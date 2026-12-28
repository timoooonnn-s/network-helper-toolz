# `tt` command reference

Nine commands, all read-only. This page documents each one: what question it
answers, why it exists, what its output looks like, and where it will mislead
you if you are not careful.

**Every example on this page is real output.** None of it is typed by hand. It
is produced by replaying the captures in `tests/captures/` through the real
code, and you can reproduce any of it from a clone with no switches and no
network:

```bash
tt health -i examples/docs-inventory.yaml --offline examples/offline --site dc1
```

`examples/offline/` is symlinks to those captures under readable names.
`dc1-core-1..4` are a four-node GNS3 fabric on FE 9.4.0.0, `dc1-edge-9` is a
real VSP7254 on VOSS 8.10 with only six commands captured - which is why it
keeps showing up as the switch with gaps - and `dc2-ctrl-1..2` are two real DvR
Controllers.

---

## Contents

- [The shape of every command](#the-shape-of-every-command) - selection, verdicts, run directories
- **Before a change** - [`tt health`](#tt-health), [`tt preflight`](#tt-preflight)
- **Around a change** - [`tt snap`](#tt-snap), [`tt expect`](#tt-expect), [`tt verify`](#tt-verify), [`tt diff`](#tt-diff)
- **Day to day** - [`tt where`](#tt-where), [`tt run`](#tt-run), [`tt dns`](#tt-dns)
- [Workflows end to end](#workflows-end-to-end)

---

## The shape of every command

### Choosing switches

Every command that talks to switches takes the same selection flags, so what
you learn once works everywhere.

| Flag | Selects |
|---|---|
| `-d GLOB` | by name: `-d 'dc1-*'`, repeatable. `-d @hosts.txt` reads a list from a file |
| `--site`, `--role`, `--group`, `--platform` | by inventory column, repeatable |
| `--where KEY=VALUE` | **any** inventory column or `data:` key, globs allowed |
| `--exclude GLOB` | drops by name, applied last, always wins |
| `--list` | print the selection and stop, touching nothing |

`--where` is the one worth knowing. Add a column to your inventory and it is
filterable the same day, with no new flag and no code change:

```text
$ tt health -i examples/docs-inventory.yaml --offline examples/offline --where upgrade_group=wave-2 --list

DEVICE      HOST        PLATFORM  SITE  ROLE  RELEASE  GROUPS
----------  ----------  --------  ----  ----  -------  --------------
dc1-core-3  192.0.2.13  voss      dc1   edge  9.4.0.0  fabric, wave-2
dc1-core-4  192.0.2.14  voss      dc1   edge  9.4.0.0  fabric, wave-2


2 switch(es) selected
```

`--list` before a real run is the cheap habit: it is the only way to be sure
`--where 'rack=B*'` means what you think before you point a tool at it.

> **Start with `--list` whenever the selection is new.** Every other flag on
> this page is read-only, but reading the wrong forty switches during a change
> window still wastes the window.

### Verdicts and exit codes

Three verdicts, not two, and the third is the important one.

| Verdict | Exit | Means |
|---|---|---|
| `PASS` | 0 | every check ran and every check was satisfied |
| `FAIL` | 1 | something was checked and contradicted |
| `INCOMPLETE` | 2 | something could not be checked, so it proved nothing |

A check that could not run is never counted as a pass. A switch that could not
be reached, a command with no parser, a release that does not have the feature -
all of those come out as `INCOMPLETE`, because "we did not look" and "we looked
and it was fine" are different answers and only one of them is safe to paste
into a ticket.

### Run directories

Unless you pass `--no-log`, every run writes a directory under `runs/`:

```
runs/2026-12-26T1836Z-snap-pre/
├── run.log          what was asked, of what, and what came back
├── report.txt       the same summary you saw on the terminal
├── snapshot.json    the facts (snap only)
└── raw/             each switch's verbatim output, one file per command
```

That directory is the evidence. `raw/` is what you attach when somebody asks
what the switch actually said, and it is why `tt` is worth running even on a
change you are confident about.

`show running-config` is deliberately **never** written to `raw/`: it carries
SNMP community strings and RADIUS keys.

### Reading without switches

| Flag | Does |
|---|---|
| `--offline DIR` | replay a saved capture directory - no network at all |
| `--dry-run` | print the commands that would be sent, connect to nothing |

`--dry-run` is how you answer "what is this going to do to my switches" before
a change window, and the answer is always "send these show commands".

---

## `tt health`

**What is already broken on these switches, right now, with no expectation file
and no prior snapshot.**

This is the one to run first, and the one to run when somebody says "something
is wrong with the fabric". It needs nothing but an inventory: no baseline, no
ticket, no expectation. It reads the switches and reports what is already not
right.

It exists because the most expensive change is the one made on top of an
existing fault. A port that was already down before you touched anything will
look exactly like something you broke, an hour into troubleshooting.

```text
$ tt health -i examples/docs-inventory.yaml --offline examples/offline --site dc1 --no-log

tt health · pre-change health
2026-12-27T22:35:04+00:00 · 5 switch(es) · 31 check(s) · 6 pass · 7 warn · 18 skip

WARN  dc1-core-1  (0 failed, 3 warned, 1 passed of 6)
    WARN  isid    numbering convention  4 I-SID(s) do not follow the 7-digit prefix+VLAN scheme: 20040, 20060, 30100, 40000. Reported, not corrected.
    WARN  ports   1/8 oper              1/8 is admin-up and down, and it is bound to a service or an MLT
    WARN  ports   1/9 oper              1/9 is admin-up and down, and it is bound to a service or an MLT
    SKIP  lacp    vlacp global enabled  not checked: show vlacp no capture of it in this capture set
    SKIP  optics  ddm monitoring        not checked: show pluggable-optical-modules config no capture of it in this capture set

WARN  dc1-core-3  (0 failed, 2 warned, 1 passed of 5)
    WARN  isid    numbering convention  3 I-SID(s) do not follow the 7-digit prefix+VLAN scheme: 20010, 20020, 20030. Reported, not corrected.
    WARN  mlt     MLT 20 members        MLT 20 (uplink-fe01-fe02) has no members - configured but carrying nothing
    SKIP  lacp    vlacp global enabled  not checked: show vlacp no capture of it in this capture set
    SKIP  optics  ddm monitoring        not checked: show pluggable-optical-modules config no capture of it in this capture set

WARN  dc1-core-2  (0 failed, 1 warned, 1 passed of 4)
    WARN  isid    numbering convention  4 I-SID(s) do not follow the 7-digit prefix+VLAN scheme: 20040, 20060, 30100, 40000. Reported, not corrected.
    SKIP  lacp    vlacp global enabled  not checked: show vlacp no capture of it in this capture set
    SKIP  optics  ddm monitoring        not checked: show pluggable-optical-modules config no capture of it in this capture set

WARN  dc1-core-4  (0 failed, 1 warned, 1 passed of 4)
    WARN  isid    numbering convention  3 I-SID(s) do not follow the 7-digit prefix+VLAN scheme: 20010, 20020, 20030. Reported, not corrected.
    SKIP  lacp    vlacp global enabled  not checked: show vlacp no capture of it in this capture set
    SKIP  optics  ddm monitoring        not checked: show pluggable-optical-modules config no capture of it in this capture set

SKIPPED - these checks could not run, so they proved nothing
    dc1-edge-9  dvr  instance state  not checked: show dvr no capture of it in this capture set
    dc1-edge-9  isid  numbering convention  not checked: show i-sid no capture of it in this capture set
    dc1-edge-9  isis  adjacencies all_up  not checked: show isis adjacencies no capture of it in this capture set
    dc1-edge-9  l3  interfaces oper  not checked: show ip interface no capture of it in this capture set
    dc1-edge-9  lacp  interfaces partner  not checked: show lacp interface no capture of it in this capture set
    dc1-edge-9  lacp  vlacp global enabled  not checked: show vlacp no capture of it in this capture set
    dc1-edge-9  mlt  all MLTs members  not checked: the members of MLT 1, 35, 38, 196, 197, 198, 199, 200 cannot be judged without show interfaces gigabitEthernet state (no capture of it in this capture set)
    dc1-edge-9  optics  ddm monitoring  not checked: show pluggable-optical-modules config no capture of it in this capture set
    dc1-edge-9  ports  interfaces oper  not checked: show interfaces gigabitEthernet state no capture of it in this capture set
    dc1-edge-9  system  software commit  not checked: show software no capture of it in this capture set

RESULT: INCOMPLETE - nothing contradicted the expectation, but 18 check(s) could not run, so they prove nothing
        Fix the gaps, or accept them deliberately with --allow-skips.
```

Read that from the bottom. The verdict is `INCOMPLETE`, not `WARN` or `PASS`,
because eighteen checks **could not run**. Nothing contradicted the expectation,
and the exit code refuses to call that health.

`dc1-edge-9` is the point of this example. It is a real production switch with
only six commands in its capture set, and the sweep says so ten times over
rather than once: no software state, no IS-IS, no LACP, no port table, no
I-SIDs, no L3, no optics, no DvR state, no global VLACP setting - and the
members of its eight MLTs cannot be judged without the port table, so they are
named and left unjudged. The switch is not reported as healthy, because nobody
established that it is.

Note the MLT line in particular. Seven of those eight MLTs are SMLT, carrying
services dual-homed to a peer. A sweep that cannot read the port table cannot
say whether a single leg of any of them is down, and saying so is the whole
job. The one thing it *could* read on that switch - its vIST, which is up -
does not appear here, because passes are hidden unless you ask for them:
`-v` shows them.

The `optics` and `vlacp global` skips on the core switches are the
release-spread case in miniature: those captures predate both commands, so the
sweep reports that it could not look rather than that there is nothing to see.

The `isid numbering convention` warnings are the tool reporting a local
convention it cannot be sure about. It never "corrects" an I-SID to match its
VLAN - genuine exceptions exist, and silently normalising one would be worse
than mentioning it.

| Flag | Does |
|---|---|
| `--groups LIST` | only some check groups, comma-separated. Default is all eleven: `system, ports, lacp, mlt, lldp, isis, isid, l3, fabric, optics, dvr` |
| `--with EXTRAS` | extra, expensive reads: `macs`, `fib`, `routes`. The MAC table alone is 1.6 MB on a busy leaf, so they are opt-in |
| `--allow-skips` | accept the gaps deliberately |

`--allow-skips` is the answer to that `INCOMPLETE`, and it does not erase
anything - the gap is still named, and the verdict line still says how many were
accepted, so a pasted result cannot be read as "everything was checked":

```text
$ tt health -i examples/docs-inventory.yaml --offline examples/offline --site dc1 --no-log --allow-skips

...
SKIPPED - these checks could not run, so they proved nothing
    dc1-edge-9  dvr  instance state  not checked: show dvr no capture of it in this capture set
    dc1-edge-9  isid  numbering convention  not checked: show i-sid no capture of it in this capture set
    dc1-edge-9  isis  adjacencies all_up  not checked: show isis adjacencies no capture of it in this capture set
    dc1-edge-9  l3  interfaces oper  not checked: show ip interface no capture of it in this capture set
    dc1-edge-9  lacp  interfaces partner  not checked: show lacp interface no capture of it in this capture set
    dc1-edge-9  lacp  vlacp global enabled  not checked: show vlacp no capture of it in this capture set
    dc1-edge-9  mlt  all MLTs members  not checked: the members of MLT 1, 35, 38, 196, 197, 198, 199, 200 cannot be judged without show interfaces gigabitEthernet state (no capture of it in this capture set)
    dc1-edge-9  optics  ddm monitoring  not checked: show pluggable-optical-modules config no capture of it in this capture set
    dc1-edge-9  ports  interfaces oper  not checked: show interfaces gigabitEthernet state no capture of it in this capture set
    dc1-edge-9  system  software commit  not checked: show software no capture of it in this capture set

RESULT: PASS - 31 check(s) on 5 switch(es), 18 not checked and accepted (--allow-skips)
```

It is on `tt health`, `tt preflight` and `tt verify`, because all three can skip
a check and all three print that advice.

### On a DvR Controller

The `dvr` group is four checks, and on a real Controller pair three of them
pass and one does not. `-v` shows the passes:

```text
$ tt health -i examples/docs-inventory.yaml --offline examples/offline --site dc2 -d dc2-ctrl-1 --no-log -v

tt health · pre-change health
2026-12-28T10:02:22+00:00 · 1 switch(es) · 13 check(s) · 3 pass · 1 fail · 9 skip

FAIL  dc2-ctrl-1  (1 failed, 0 warned, 3 passed of 13)
    FAIL  dvr     domain resolved         this node has resolved 1 of the 2 member(s) its DvR domain declares - it has not paired with the rest, so anything it reports about DvR hosts or routes covers only its own ports
    ...
    ok    dvr     backbone resolved       all 1 DvR node(s) of this area are resolved
    ok    dvr     instance state          DvR Controller in domain 1, up
    ok    dvr     interfaces advertising  advertises 1 subnet(s) to the domain, from 1 DvR interface(s)

RESULT: FAIL - 1 of 13 check(s) failed on 1 of 1 switch(es)
```

Two of those are worth reading twice.

**`backbone resolved` passes while `domain resolved` fails**, and both are
right. They count different things: `show dvr backbone-members` counts the
nodes of this switch's own *area* and finds all of them, while
`show dvr members` counts the *domain's* declared membership and finds one of
two. A node can have resolved its whole area and still be missing a domain
member, so the area count is reported beside the domain count and never
instead of it. Judging membership by the area count alone passes a Controller
that has paired with nobody - which is exactly what these two are.

**`interfaces advertising`** asks whether this Controller distributes anything
at all. The Controllers hold the gateways; a Leaf is never given a Controller
address and learns every subnet it routes to from `show dvr routes`. So a
Controller advertising nothing is an outage for every Leaf in its domain -
while `show dvr` reports Role Controller and Operational State Up and every
other check here passes.

The shape of that fault was measured on a live 9.4.0.0 Controller on
2026-12-28, because the first version of this check guessed it and guessed
wrong. Three things do **not** cause it:

| Tried | What the switch did |
|---|---|
| shut the VSN's only access port | the route stays - a DvR subnet is advertised on configuration, not on port state |
| remove the VLAN's I-SID | refused: `Error: Disable DVR on vlan before changing or deleting i-sid` |
| turn IP Shortcuts off | **both** tables empty and Operational State goes Down, which `instance state` already reports |

What does cause it is `no dvr enable` on the VLANs: the interfaces stay
**listed**, with Admin State `disable`, and the routes go. The first version of
this check filtered the interfaces on their admin state before comparing, which
is the one state this fault switches off - so it found nothing to compare and
**passed**, on a Controller routing nothing. The check now counts what is
listed, and names how many are disabled.

The per-host DvR tables - `host-entries`, `database`, `backbone-entries` -
are **not** in this sweep. They carry a row per host in the domain, and they
are searched one address at a time by [`tt where`](#tt-where).

---

## `tt preflight`

**Is it safe to reboot these switches right now.**

A health check asks "is anything broken". Preflight asks a narrower and harder
question: if this switch goes away for four minutes, what goes away with it.

```text
$ tt preflight -i examples/docs-inventory.yaml --offline examples/offline --group wave-1 -o runs

tt preflight · safe to reboot
2026-12-26T18:57:57+00:00 · 2 switch(es) · 12 check(s) · 4 pass · 4 fail · 2 warn · 2 skip

FAIL  dc1-core-1  (2 failed, 1 warned, 2 passed of 6)
    FAIL  vist      dc1-core-1 peer          1 MLT(s) are configured as SMLT (20) but this switch has no vIST: there is no peer to carry them while it reboots
    FAIL  vist      dc1-core-1 smlt_active   MLT 20 are configured as SMLT but are running as 'norm' - they have no peer leg right now, so rebooting takes the whole service and not half of it
    WARN  ports     dc1-core-1 single_homed  1 service port(s) are not in an MLT, so they have no second path and go down with the switch: 1/4
    SKIP  software  dc1-core-1 free_space    free space on flash: not checked: dir no capture of it in this capture set

FAIL  dc1-core-2  (2 failed, 1 warned, 2 passed of 6)
    FAIL  vist      dc1-core-2 peer          1 MLT(s) are configured as SMLT (20) but this switch has no vIST: there is no peer to carry them while it reboots
    FAIL  vist      dc1-core-2 smlt_active   MLT 20 are configured as SMLT but are running as 'norm' - they have no peer leg right now, so rebooting takes the whole service and not half of it
    WARN  ports     dc1-core-2 single_homed  1 service port(s) are not in an MLT, so they have no second path and go down with the switch: 1/4
    SKIP  software  dc1-core-2 free_space    free space on flash: not checked: dir no capture of it in this capture set

RESULT: FAIL - 4 of 12 check(s) failed on 2 of 2 switch(es)

run directory: runs/2026-12-26T1857Z-preflight
```

Both switches **fail**, and the reason is worth reading closely:

> `MLT 20 are configured as SMLT but are running as 'norm' - they have no peer
> leg right now, so rebooting takes the whole service and not half of it`

That is the check earning its place. `MLT 20` is configured as SMLT, so the
diagram says it is dual-homed and the reboot is safe. It is running as `norm`,
so it is not. Everything downstream of it drops. A human reading `show mlt`
sees `smlt` in the ADMIN column and moves on; the difference between the ADMIN
and CURRENT columns is exactly the thing that is easy to miss at 23:00.

The `single_homed` warning is the companion: ports carrying a service that are
in no MLT at all have no second path by design, and go down with the switch.
That is often fine and intended - it is a warning, not a failure, and the ports
are named so you can decide.

`free_space` now reads `dir` and reports the real figure, e.g.
`5,780 MiB free, 97% of the filesystem - room for an image`. The threshold it
compares against (`--min-free-mb`, 800 by default) is **a floor chosen to clear
an image with room to spare, not a vendor figure** - so the finding always prints
the actual free space beside it, and a wrong threshold is visible rather than
silently deciding an upgrade. On a switch whose capture set has no `dir`, it is
still a `SKIP`: "not checked" rather than an implied "there is room".

---

## `tt snap`

**Read the switches and write down what they said, before you change anything.**

```text
$ tt snap -i examples/docs-inventory.yaml --offline examples/offline -d dc1-core-1 --label pre -o runs

tt snap · pre · 2026-12-26T18:36:25+00:00 (offline)

  ok        dc1-core-1: 23/27 command(s), 20 fact group(s), 4 gap(s)
snapshot: runs/2026-12-26T1836Z-snap-pre/snapshot.json
run directory: runs/2026-12-26T1836Z-snap-pre

after the change, either:
  tt diff pre --now -i examples/docs-inventory.yaml -d dc1-core-1
      what changed, no expectation file needed
  tt expect --from runs/2026-12-26T1836Z-snap-pre/snapshot.json -o expected.yaml
      then edit it and `tt verify`, to assert what the ticket promised
```

`23/27 command(s)` is not an error - four commands in the set are not available
on every release, and `4 gap(s)` says the snapshot recorded which. These
captures predate the optics and error-counter commands, which is exactly the
release-spread case the gap list is for. `20 fact group(s)` is what was
successfully parsed into facts that can be compared later.

Note what it tells you to do next. There are two ways on from here and the tool
names both rather than assuming:

- **`tt diff`** when you want to know *what changed*. No expectation file, no
  editing, works for any change.
- **`tt expect` → `tt verify`** when you want to assert *what the ticket
  promised*. More work, and the only one that catches "the change did not break
  anything, and also did not do anything".

Use `diff` by default. Use `expect`/`verify` when a ticket has to be signed off
against what it claimed it would do.

---

## `tt expect`

**Draft an expectation file from a snapshot, for you to edit.**

```text
$ tt expect --from runs/2026-12-26T1836Z-snap-pre/snapshot.json -o runs/expected.yaml

wrote runs/expected.yaml

Edit it: every line says what was already true. Change the ones the ticket
changes, delete what it does not care about, then:
  tt verify --expect runs/expected.yaml
```

The draft describes what was **already true**. That is the point: you do not
write an expectation from scratch, you take the current state and edit the
handful of lines the change is supposed to alter, then delete everything the
ticket does not care about.

Writing an expectation from nothing is how you end up asserting the wrong I-SID
on the wrong port with great confidence. Starting from what the switch actually
said means every line you did not touch is already correct.

---

## `tt verify`

**Read the switches and check them against an expectation file.**

```text
$ tt verify -i examples/docs-inventory.yaml --offline examples/offline -d dc1-core-1 --expect runs/expected.yaml --no-log

tt verify · read-back after the change
2026-12-26T18:36:25+00:00 · 1 switch(es) · 108 check(s) · 105 pass · 3 warn

WARN  dc1-core-1  (0 failed, 3 warned, 105 passed of 108)
    WARN  isid  I-SID 20040 convention  I-SID 20040: 20040 is not 7 digits, so it follows no scheme here. Recorded, not corrected - genuine exceptions exist.
    WARN  isid  I-SID 20060 convention  I-SID 20060: 20060 is not 7 digits, so it follows no scheme here. Recorded, not corrected - genuine exceptions exist.
    WARN  isid  I-SID 40000 convention  I-SID 40000: 40000 is not 7 digits, so it follows no scheme here. Recorded, not corrected - genuine exceptions exist.

RESULT: PASS - 108 check(s) on 1 switch(es)
```

108 checks from one expectation file, on one switch. `PASS` here means every
one of them ran and was satisfied - had any been unreadable it would be
`INCOMPLETE` instead, with the skipped ones listed.

This is the "read" step of generate-read-apply: the thing you paste into the
ticket to show the change did what it said.

---

## `tt diff`

**What changed between two snapshots.**

```text
$ tt diff pre post -o runs

tt diff · pre (2026-12-26T18:36:25+00:00) -> post (2026-12-26T18:36:25+00:00)
1 switch(es) compared · 1 change(s) on 1

dc1-core-1
   port_states
      ~ 1/3  oper_up: true -> false

RESULT: CHANGED - 1 changed
```

One change, named precisely: port `1/3` went from up to down on `dc1-core-1`,
and nothing else about that switch moved.

**This is the command that exists because of a specific daily annoyance.**
Extreme switches print an execution-time banner at the top of nearly every
command:

```
************************************************************************************
		Command Execution Time: Sun Nov 22 18:29:56 2026 UTC
************************************************************************************
```

Diff two captures taken a minute apart with any ordinary diff tool and every
single command reports a difference, because the clock moved. `tt diff`
compares *parsed facts*, not text, so the banner is not in the comparison at
all - along with uptimes, counters and every other field that changes on its
own. What is left is what somebody did.

You do not need a second snapshot. `--now` reads the switches live and compares
against a stored one:

```text
$ tt diff pre --now -i examples/docs-inventory.yaml --offline examples/offline-after -d dc1-core-1 -o runs

run directory: runs/2026-12-26T1836Z-diff-now

tt diff · pre (2026-12-26T18:36:25+00:00) -> now (2026-12-26T18:36:26+00:00)
1 switch(es) compared · 1 change(s) on 1

dc1-core-1
   port_states
      ~ 1/3  oper_up: true -> false

RESULT: CHANGED - 1 changed
```

A label (`pre`, `post`) resolves to the newest run with that label. A path to a
`snapshot.json` works too, and `last` means the most recent snapshot of any
label.

---

## `tt where`

**Which switch and which port is this MAC, IP or hostname on.**

A MAC appears in the forwarding table of nearly every switch in its service,
and all but one of those rows is the switch telling you *which way it forwards*,
not where the device is. Believing the first hit is how you end up at the wrong
patch panel.

So every sighting is **placed**, and only `edge` - a front port with nothing
switch-like behind it - means the device is there:

```text
$ tt where -i examples/docs-inventory.yaml --offline examples/offline --site dc1 --no-log 0c:bc:fa:d2:01:01

tt where · 5 switch(es) read · 1 target(s)

DIRECTION ONLY  0c:bc:fa:d2:01:01
                not on any switch that was read: dc1-core-4 learned it over the fabric from fe-03. Look there

```

`DIRECTION ONLY`, and it names the next place to look. `dc1-core-4` learned
that MAC over the fabric from `fe-03`, so `fe-03` is where to ask next. (The
name comes from the switch's own `DEST-SYSNAME`, which is why it is the
switch's hostname rather than the inventory's name for it.)

### Following a direction

A direction usually names the next switch: a `fabric` row names the BEB that
learned the MAC, a `behind-switch` row names the LLDP neighbour. So when the
answer is a direction, `tt where` reads **that switch, and only that one**.
There is no sweep, because the fabric has already said where to look. Start
from any one switch you can reach:

```text
$ tt where -i examples/docs-inventory.yaml --offline examples/offline -d dc3-leaf-1 --no-log 00:50:79:66:68:07

tt where · 1 switch(es) read, 1 more followed · 1 target(s)

FOUND           00:50:79:66:68:07
                on dc3-leaf-2 port 1/4 (VLAN 40)
                followed: dc3-leaf-1 learned it over the fabric from fe-02 -> read dc3-leaf-2

```

When the switch it was sent to has nothing better, that is said too, rather
than "look there" about a switch that has already answered:

```text
$ tt where -i examples/docs-inventory.yaml --offline examples/offline -d dc1-core-4 --no-log 0c:bc:fa:d2:01:01

tt where · 1 switch(es) read, 1 more followed · 1 target(s)

DIRECTION ONLY  0c:bc:fa:d2:01:01
                dc1-core-3's own address: dc1-core-4 learned it over the fabric from fe-03, and dc1-core-3 holds it as its own
                followed: dc1-core-4 learned it over the fabric from fe-03 -> read dc1-core-3

```

What keeps it from becoming a sweep:

| Limit | Default | |
|---|---|---|
| `--max-hops N` | 3 | rounds; each round reads only the switches the last one named |
| `--follow-limit N` | 10 | extra switches in all. Forty MACs pointing at forty BEBs stop here, and the report names the ones it did not read |
| `--exclude GLOB` | | still wins over a pointer |
| `--no-follow` | | read the selection and nothing else |

A followed switch is taken from the **whole inventory**, not only the
selection, because the switch a MAC table points at is usually outside it.
It is read with the same MAC-table and topology commands as the rest.
`--dry-run` cannot list those switches, because nobody knows which they are
until the selection has answered. It says how many there could be at most.

**The name is the catch.** A switch names its neighbour by the neighbour's
**system name** (`fe-02`), not by the inventory's name for it (`dc3-leaf-2`).
`tt where` matches the pointer against the inventory name, ignoring case and a
domain, and against a `sysname` key under `data:`:

```yaml
  - name: dc3-leaf-2
    host: 192.0.2.32
    data: {sysname: fe-02}
```

Where an estate keeps both names the same, nothing has to be added. A pointer
that matches no device is reported as `not followed`, with the line to add.
One that matches two devices is not guessed at, unless exactly one of them is
in the same site as the switch that named it. A forwarding table points within
its own fabric, and labs reuse `fe-01` across fabrics constantly. An ERS switch
is named and not read.

### In a DvR estate

In a DvR estate the Controllers hold the routing interfaces, so an edge switch
has no ARP table and ARP alone answers nothing. `show dvr host-entries` is read
first:

```text
$ tt where -i examples/docs-inventory.yaml --offline examples/offline --site dc2 --no-log 10.10.40.2

tt where · 2 switch(es) read · 1 target(s)

FOUND           10.10.40.2 = 00:50:79:66:68:07 (DvR: dc2-ctrl-2; ARP: dc2-ctrl-2)
                on dc2-ctrl-2 port 1/4 (I-SID 20040), from that node's own DvR host-entries - it learned the host on its own UNI port, so the port is real
                note: dc2-ctrl-1, dc2-ctrl-2 have paired with no other DvR node (Remote: 0 out of 0), so each knows only its own ports. In a working domain one node answers for all of them - this one is not distributing

```

Three things in that answer:

1. **Where the MAC came from** - `DvR: dc2-ctrl-2; ARP: dc2-ctrl-2`. If two
   switches disagree about a MAC, that is itself the finding.
2. **Why the port is real** - the node learned the host on its own UNI port.
   On any other row the port is the local path towards the owner, not the
   access port, and saying so is the difference between a location and a
   direction.
3. **That the domain is not healthy** - these two Controllers have paired with
   nobody, so each knows only its own ports.

Normally **one node per domain is enough**: a node that has paired with the
domain holds what its peers distributed, and `tt where` stops there rather than
logging in to the rest. It checks that from `show dvr members`, which prints
`<resolved> out of <total>`. When those do not match, asking one node proves
nothing:

```text
$ tt where -i examples/docs-inventory.yaml --offline examples/offline --site dc2 -d dc2-ctrl-1 --no-log 10.10.40.2

tt where · 1 switch(es) read · 1 target(s)

INCOMPLETE      10.10.40.2
                not in ARP, and not in DvR on the 1 node(s) asked - this DvR search was partial - only 1 of the domain's 2 DvR node(s) were asked. A node answers only for hosts on its own ports, so this is not absence
                note: dc2-ctrl-1 has paired with no other DvR node (Remote: 0 out of 0), so each knows only its own ports. In a working domain one node answers for all of them - this one is not distributing

```

`INCOMPLETE`, never `NOT FOUND`. An empty answer from one DvR node reads
exactly like "that host does not exist", and acting on it means walking to a
patch panel that never had the device. The two notes separate the two problems,
because "select more switches" is the wrong advice when DvR distribution is the
thing that is down.

#### Which nodes' host tables are read

`show dvr host-entries` on a Controller is the big DvR read: every host in the
domain. So it is read from as few nodes as possible. Every selected switch
answers `show dvr members` first, which is small, and which says both which
switches are in a domain and which of them have paired with all of it. One
such node per domain is enough, and only its host tables are read. A node is
read itself only when nothing that answers for its domain lists it. That is
the lab's state above, so there both Controllers are read.

A switch with no DvR instance answers `There is no DVR instance.` That is not
an error, and it is not counted as a DvR node that was asked. Before
2026-12-28 it was. On a live `--site` run, every switch outside the domain
then counted towards the domain's member total, and a search that had reached
part of the domain could pass for one that had reached all of it.

#### When nothing selected is in DvR

Start from the few switches you know and DvR is still asked. **One** switch
with the inventory's Controller role, the selection's own site first:

```text
$ tt where -i examples/docs-inventory.yaml --offline examples/offline -d dc1-core-1 --no-log 10.10.40.1

tt where · 1 switch(es) read, 1 more followed · 1 target(s)

  note: no DvR node in the selection, so dc2-ctrl-1 (role controller) was asked for DvR

FOUND           10.10.40.1 = 00:50:79:66:68:06 (DvR: dc2-ctrl-1; ARP: dc2-ctrl-1)
                on dc2-ctrl-1 port 1/4 (I-SID 20040), from that node's own DvR host-entries - it learned the host on its own UNI port, so the port is real
                note: this DvR search was partial - only 1 of the domain's 2 DvR node(s) were asked. A node answers only for hosts on its own ports, so this is not absence
                note: dc2-ctrl-1 has paired with no other DvR node (Remote: 0 out of 0), so each knows only its own ports. In a working domain one node answers for all of them - this one is not distributing

```

In a paired domain that one switch answers for all of it. In this lab it
cannot, and the answer says so rather than reading the rest. tt does not go on
to read every switch with the role either, because nothing parsed says which
domain a switch is in, and counting another domain's Controller as asked would
turn a partial search into a complete-looking one.

The role is the inventory's, never the hostname's: the function segment of a
name is not trusted, and where Controllers sit per site type is not written
down. `--dvr-role` changes the value (globs allowed). `--no-follow` turns the
seeding off along with the rest of the following.

#### A MAC, from DvR

A DvR host row carries the MAC as well as the address, so a MAC query is looked
up there too. It isn't when the forwarding tables already put it on a port:

```text
$ tt where -i examples/docs-inventory.yaml --offline examples/offline --site dc2 --no-log 00:50:79:66:68:07

tt where · 2 switch(es) read · 1 target(s)

FOUND           00:50:79:66:68:07 = 10.10.40.2 (DvR: dc2-ctrl-2)
                on dc2-ctrl-2 port 1/4 (I-SID 20040), from that node's own DvR host-entries - it learned the host on its own UNI port, so the port is real
                note: dc2-ctrl-1, dc2-ctrl-2 have paired with no other DvR node (Remote: 0 out of 0), so each knows only its own ports. In a working domain one node answers for all of them - this one is not distributing

```

#### Who learned the host, as against which way it is

`show dvr backbone-entries` is read alongside the host table, and it answers a
question the host table cannot. A host entry gives a `NEXT HOP`; on an entry
that was relayed, that is the node the path goes **through**, which in a domain
with a BCB between its Controllers is a backbone switch with no host on it at
all. The backbone table gives the `ADV-CONTROLLER`: the node that learned the
host on its own UNI port and advertised it. When the search finds only a
direction, `tt where` reads that node, the same way it follows a MAC table's
pointer. Its own host row names the port. The next hop is followed only when no
Controller is named, so a relayed entry never sends anyone to the BCB in
between.

It is also the only source of a MAC when none of the nodes asked holds a host
entry of its own for the address, which is the ordinary state anywhere but the
one Controller whose port the host is on.

In the captures above both Controllers name themselves, because neither has
paired with anything - so the case the column exists for has no real output
here. `docs/captures-wanted.md` asks for it; until then it is covered by
`tests/reconstructed/`, which is kept apart from the real captures on purpose.

### Without DvR

Office estates need nothing special - the IP resolves through the switches' own
ARP and the MAC is placed by the forwarding tables, with no DvR step and no DvR
caveats. The one requirement is that **something in the selection routes for the
address**: a switch only has ARP for a subnet it is the gateway for. If your
gateway is a firewall, give `tt where` the MAC instead, which needs no gateway.

**ERS is one hop short.** There is no ERS forwarding-table parser, so when the
trail ends at an ERS access switch `tt where` names that switch and says it
cannot read it, rather than guessing.

---

## `tt run`

**Send one read-only show command to many switches.**

The raw form is a `cat` of every switch's answer, with a header per device -
useful when you want to read exactly what the switch said.

The interesting form is `--parse`, which turns the output into typed records
and tables them, so you can sort and filter instead of reading thirty screens:

```text
$ tt run -i examples/docs-inventory.yaml --offline examples/offline --site dc1 -c "show mlt" --parse \
       --field device,mlt_id,name,members,current_type --row-where admin_type=smlt --no-log

DEVICE      MLT_ID  NAME                MEMBERS               CURRENT_TYPE
----------  ------  ------------------  --------------------  ------------
dc1-core-1  20      smlt-fe03           1/5                   norm
dc1-core-2  20      smlt-fe03           1/5                   norm
dc1-edge-9  35      MLT035.s.1/2/23/24  1/1, 1/2, 1/23, 1/24  smlt
dc1-edge-9  38      s129                1/29                  smlt
dc1-edge-9  196     f110                1/10                  smlt
dc1-edge-9  197     f143                1/43                  smlt
dc1-edge-9  198     f115                1/15                  smlt
dc1-edge-9  199     f145                1/45                  smlt
dc1-edge-9  200     f146                1/46                  smlt
```

That is one line answering a question that is otherwise a careful read of five
switches: *which MLTs are configured as SMLT, and what are they actually doing?*
`dc1-core-1` and `dc1-core-2` say `admin_type=smlt` but `current_type=norm` -
the same fault `tt preflight` fails on, found here by filtering.

| Flag | Does |
|---|---|
| `-c CMD` | the command, repeatable. Words may be abbreviated as on the switch |
| `--parse` | parse into records and table them |
| `--field A,B` | only these columns |
| `--row-where FIELD=VALUE` | only rows matching - **rows**, not switches |
| `--csv FILE`, `--json` | write it out |
| `--parsable` | list every command `--parse` understands, and exit |

> `--row-where` filters **rows of output**; `--where` filters **which switches
> to ask**. They are deliberately different words because they are different
> objects, and having one flag mean both was a bug once.

Only read-only commands are accepted, and that is enforced by the session
library before anything is sent - not by a word list in this tool.

---

## `tt dns`

**Resolve many names or addresses at once.**

```text
$ tt dns one.one.one.one dns.google

QUERY            RESULT            STATUS  COUNT
---------------  ----------------  ------  -----
dns.google       8.8.4.4, 8.8.8.8  ok      2
one.one.one.one  1.1.1.1, 1.0.0.1  ok      2

2 looked up · 2 resolved · 2 with more than one address
```

And in reverse, which is the direction that gets used in practice - *what is
registered in this subnet?*

```text
$ tt dns --reverse 1.1.1.1 8.8.8.8

QUERY    RESULT                                 STATUS  COUNT
-------  -------------------------------------  ------  -----
1.1.1.1  one.one.one.one, 1.1.1.1.in-addr.arpa  ok      2
8.8.8.8  dns.google, 8.8.8.8.in-addr.arpa       ok      2

2 looked up · 2 resolved · 2 with more than one address
```

Input comes from wherever is convenient: arguments, `-f file`, `-f -` for a
pipe, a CIDR, or the inventory itself. The `COUNT` column and the
`with more than one address` summary exist because a name with two A records,
or an address with two PTRs, is usually the thing you were looking for.

---

## Workflows end to end

### A change window

```bash
tt health   --site dc1 --list          # check the selection first
tt health   --site dc1                 # what is already broken, before you touch it
tt preflight --group wave-1            # is it safe to reboot these
tt snap     --group wave-1 --label pre # the evidence, before
#   ... make the change ...
tt diff     pre --now --group wave-1   # what actually changed
```

Four commands, and the last one is the one you paste into the ticket. If the
ticket needs a signed-off assertion rather than a changelog, swap the last step:

```bash
tt expect --from runs/<run>/snapshot.json -o expected.yaml
#   ... edit expected.yaml: change what the ticket changes, delete the rest ...
tt verify --group wave-1 --expect expected.yaml
```

### An upgrade, in waves

```bash
tt health    --where upgrade_group=wave-1     # is the wave healthy to begin with
tt preflight --where upgrade_group=wave-1     # can these reboot
tt snap      --where upgrade_group=wave-1 --label pre-w1
#   ... upgrade ...
tt diff      pre-w1 --now --where upgrade_group=wave-1
```

Put `upgrade_group` in the inventory once and `--where` filters on it
immediately. Nothing in `tt` knows what an upgrade group is.

### Somebody asks where a device is

```bash
tt where --site dc1 00:50:79:aa:bb:cc     # a MAC, in any spelling
tt where --site dc1 10.7.35.10            # an IP: DvR first, then ARP
tt where --site dc1 -f macs.txt           # a pasted column of them
```

### Something is wrong and you do not know what

```bash
tt health --site dc1                              # start here
tt run --site dc1 -c "show isis adjacencies" --parse --row-where state=DOWN
tt diff last --now --site dc1                      # changed since the last snapshot?
```

---

## Where the facts come from

Parsing is [`fabric-weft`](https://github.com/timoooonnn-s/fabric-engine-parser),
a separate library of frozen dataclass parsers for Fabric Engine show commands.
`tt` does not parse anything itself: it selects switches, runs read-only
commands, turns records into facts, and judges them.

If a command has no parser, `tt` says so and the check becomes a `SKIP`, which
becomes `INCOMPLETE`. It does not guess, and it does not quietly pass.

