"""statecheck: the read step of generate / read / apply.

Two questions, one body of code:

* **Health** - `tt health` - is anything already broken on these switches?
  Asked before a big change or a software upgrade, with no expectation file:
  the rules are the ones that are true of a healthy Fabric Engine node whatever
  the ticket says.
* **Verify** - `tt verify` - did this change produce the state the ticket
  promised? Asked after the paste, against an expectation seeded from the
  pre-change snapshot and edited by hand.

Both end in a pass/fail a change record can carry, and neither ever writes to a
device.
"""

from telltale.tools.statecheck.snapshot import Snapshot, build_snapshot

__all__ = ["Snapshot", "build_snapshot"]
