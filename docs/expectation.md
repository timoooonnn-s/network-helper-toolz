# The expectation file

What `tt verify` checks against. Seeded by `tt expect`, then edited by you.

Every key is **optional**: write only what the ticket is about. What you leave
out is not checked, and the report says how many assertions the file made, so a
pass over four and a pass over ninety cannot be mistaken for each other.

A key this file does not know is an **error**, not a silent pass. `opr: up`
instead of `oper: up` fails the run rather than quietly asserting nothing.

## Shape

```yaml
schema: 1                       # refused if it is not 1
change: CHG0012345              # recorded in the report and the run directory
label: "read-back after the change"
seeded_from: snapshots/pre.json # written by `tt expect`; provenance, not checked

devices:
  dc1-s1-01:
    system:
      release: "9.4.2.0"        # must still be this. A software upgrade changes it
      min_uptime: 86400         # seconds; fails if the switch rebooted since the snapshot

    ports:
      "1/1": {admin: up, oper: up, name: "uplink-to-core-01"}
      "1/2": up                 # shorthand for {oper: up}
      "1/48": {admin: down}

    lacp:
      "1/1":
        aggregating: true
        partner_system_id: "00:11:22:33:44:55"   # the far end's system MAC
        partner_key: 35

    mlt:
      35: {oper: up, name: "MLT035", members: ["1/1", "1/2"], aggregated: true}

    vist: {state: up, peer: "10.0.0.2"}
    # or, to assert there is none:
    # vist: {absent: true}

    lldp:
      "1/1": {system_name: dc1-s1-02, remote_port: "1/1"}
      "1/2": dc1-s1-03          # shorthand for {system_name: ...}

    isis:
      all_up: true              # every adjacency the switch has, including new ones
      adjacencies:
        "1/1": {host_name: dc1-s1-02, state: UP}
        "1/2": dc1-s1-03        # shorthand for {host_name: ..., state: UP}

    isid:
      2710735:
        vlan: 735
        ports: ["1/10", "1/11"]
        min_macs: 1             # needs `--with macs`

    l3:
      interfaces:
        Vlan735: {ip: "10.7.35.1", oper: up, vrf: GlobalRouter}
      arp: ["10.7.35.10"]       # must still resolve

    fabric:
      advertised_isids: [2710735]   # in this node's IS-IS database, not just its config
      nickname: "0.00.11"
```

## Keys

A link state is written `up` / `down`; `true` / `false` are accepted too.
Anything else is an error rather than a guess.

| Section | Key | Checked against | Notes |
|---|---|---|---|
| `system` | `release` | `show software`, then `show sys-info` | |
| | `min_uptime` | `show sys-info` | Seconds. Catches an unplanned reboot |
| `ports` | `admin`, `oper` | `show interfaces gigabitEthernet state` | A failed `oper` carries who last changed it and when |
| | `name` | `… gigabitEthernet name` | |
| `lacp` | `aggregating` | `show lacp interface` | |
| | `partner_system_id` | | No partner at all is reported as such, not as a value mismatch |
| | `partner_key` | | |
| `mlt` | `oper` | `show mlt` | LACP operational state, or any member up on a static MLT. The report says which rule it used |
| | `members` | | Order does not matter. Missing and unexpected members are named separately |
| | `name`, `aggregated` | `show mlt`, `show lacp interface` | |
| `vist` | `absent` | `show virtual-ist` | `true` asserts there is no vIST |
| | `state`, `peer` | | |
| `lldp` | `system_name` | `show lldp neighbor`, else the summary | |
| | `remote_port` | | |
| `isis` | `all_up` | `show isis adjacencies` | Covers adjacencies that appear *after* the change, which a per-port list cannot |
| | `adjacencies.<port>` | | `1/1` and `Port1/1` both match |
| `isid` | `vlan` | `show i-sid` | Also reports the numbering convention, without correcting it |
| | `ports` | `show i-sid`, `… gigabitEthernet i-sid` | A binding the ticket did not mention is a **warning**, not a failure |
| | `min_macs` | `show i-sid mac-address-entry` | Skipped unless `--with macs`. Proves the service carries an end device |
| `l3` | `interfaces.<name>.ip` / `.oper` / `.vrf` | `show ip interface` | The gateway check |
| | `arp` | `show ip arp` | A host that is legitimately off will fail this - keep only the ones that matter |
| `fabric` | `advertised_isids` | `show isis spbm i-sid all` | Only this node's own (`config`) rows. The difference between "the paste took" and "the service works" |
| | `nickname` | | |

## Seeding

```bash
tt expect --from snapshot.json -o expected.yaml [--ports up|all|none] [-d DEVICE]
```

`--ports` decides how many ports are seeded:

- `up` (default) - the admin-up ports. A down, unpatched access port is normal,
  and seeding forty of them creates a failure the first time somebody patches one.
- `all` - every port, for a change that must not move anything at all.
- `none` - no ports section; write it yourself.

LACP is seeded only for ports that have a real partner: asserting
"no partner" on every unused port is noise that hides the one that matters.
Platform I-SIDs (the fabric's own, at or above 15999999) are left out.

A device that was **not read** in the snapshot is seeded as a marked gap, never
as facts.

## Checking the draft before the window

The seed says what was true. Run `tt verify` against the unchanged switches
straight after seeding: every line should pass. A line that fails is a typo in
your edit, found days early rather than at 23:30.
