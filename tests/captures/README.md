# Test captures

Real `show` output, copied from `fabric-engine-parser/tests/fixtures/` so this
repository's tests need no sibling checkout and no device.

| Folder | Source | Evidence |
|---|---|---|
| `fe-9.4-gns3-lab6-fe-01` … `-fe-04` | Four GNS3 lab nodes on FEGNS3.9.4.0.0.GA, captured 2026-11-22. An IS-IS fabric of four, two LACP MLTs, CVLAN and ELAN I-SIDs, a CLIP, end-device traffic. | **Real** |
| `prod-vsp7254-voss8.10` | A real production VSP 7254XSQ, most likely 8.10.x. Only six commands were captured, which is why it is here: it is the release-spread case, and a tool must report its gaps as skips rather than as passes. | **Real** |

`show running-config`, `show isis lsdb` and the route tables are deliberately
**not** copied: nothing here reads them, the config is the one output that can
carry SNMP and RADIUS secrets, and the others are large. A capture of
`show vlacp interface` exists nowhere yet, which is why `nh verify` reports
that command as captured-but-unparsed rather than silently passing.

Each file is named as `fabric-engine-parser` names it - spaces to `_`, hyphens
kept. `nethelp.core.runners.CaptureRunner` reads both that spelling and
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
