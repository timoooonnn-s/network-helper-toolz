# Test captures

Real `show` output, copied from `fabric-engine-parser/tests/fixtures/` so this
repository's tests need no sibling checkout and no device.

| Folder | Source | Evidence |
|---|---|---|
| `fe-9.4-gns3-lab6-fe-01` … `-fe-04` | Four GNS3 lab nodes on FEGNS3.9.4.0.0.GA, captured 2026-11-22. An IS-IS fabric of four, two LACP MLTs, CVLAN and ELAN I-SIDs, a CLIP, end-device traffic. | **Real** |
| `prod-vsp7254-voss8.10` | A real production VSP 7254XSQ, most likely 8.10.x. Only six commands were captured, which is why it is here: it is the release-spread case, and a tool must report its gaps as skips rather than as passes. It is also the only set with a **real vIST** (`IST STATUS up`, peer 10.41.8.10, Slave) and eight MLTs of which seven are SMLT, which is what the vIST and MLT checks are tested against. | **Real** |
| `fe-9.4-dojo-fabric4-fe-01`, `-fe-02` | Two nodes of the fabric-dojo `fabric4` lab on FE 9.4.0.0 (5520-24T), captured 2026-12-26. Copied for three commands no other set here has: `show vlacp interface`, `show interfaces gigabitEthernet error` and `show pluggable-optical-modules config`. | **Real** |

`show running-config`, `show isis lsdb` and the route tables are deliberately
**not** copied: nothing here reads them, the config is the one output that can
carry SNMP and RADIUS secrets, and the others are large. The same rule drops
the four per-port optics forms and the bare `show vlacp` from the fabric4 sets
below - no parser reads them, so a copy here would be weight with no evidence
in it.

Each file is named as `fabric-engine-parser` names it - spaces to `_`, hyphens
kept. `telltale.core.runners.CaptureRunner` reads both that spelling and
`command_slug()`'s, because the library disagrees with itself; see its
docstring.

## `fe-9.4-dojo-dvr4-fe-01/`, `fe-9.4-dojo-dvr4-fe-02/`

Two real **DvR Controllers**, read over the serial console on 2026-12-26 after
DvR was configured by hand on the fabric-dojo lab (FE 9.4.0.0, 5520-24T). Both
sets are here on purpose and neither is redundant: each Controller holds only
its own host (`fe-01` has `10.10.40.1`, `fe-02` has `10.10.40.2`) and each names
only itself in `show dvr members` while both print `1 out of 2`.

That pair is the whole evidence for `nh where`'s DvR rules, so one of them alone
would be a capture set that looks like a complete DvR domain - the exact mistake
`tests/test_locate_dvr.py` exists to prevent. Ask `fe-01` alone for
`10.10.40.2` and everything succeeds: one node, reachable, answering normally,
finding nothing. Only the member count shows half the estate was never asked.

The addresses ending `.252` and `.253` are the Controllers' own interface
addresses, which appear as `LOCAL` entries on `cpp` and are not hosts.

## `fe-9.4-dojo-fabric4-fe-01/`, `fe-9.4-dojo-fabric4-fe-02/`

The three commands these sets exist for, and what each one does and does not
prove:

* **`show vlacp interface`** — VLACP is enabled by hand on the core link `1/1`
  of both nodes and nowhere else, so the capture carries one `true/true/UP` row
  against 25 disabled ones. That proves both tables are found and merged by
  port. It does **not** contain the state the check is for - configured, and
  the far end not answering - because the lab has no transport network to
  break; `test_vlacp_configured_and_not_answering_is_a_failure` constructs that
  row from this one and says so.
* **`show interfaces gigabitEthernet error`** — **every counter is zero**, on
  every port, in every real capture of this command that exists. So these prove
  the table is located and 26 rows are read, and nothing whatever about which
  value lands in which field. The tests that assert a count construct the row.
* **`show pluggable-optical-modules config`** — the factory state, which is the
  finding: `ddm-monitor : disabled` with `ddm-traps-send : enabled`. Nothing is
  watching the optics, so no trap can ever be sent, and reading the trap
  setting alone says alerting is on. This is real output, not a contrivance -
  it is what every switch in the estate says.

The per-port optics forms were captured at the same time and are **not** here:
the Digital Twin has no optics fitted, so `basic`, `temperature` and `voltage`
give a real header with zero rows and `detail` gives nothing at all. A header
without a row cannot prove a row parser. `docs/captures-wanted.md` asks for the
production capture that would.
