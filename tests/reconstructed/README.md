# Reconstructed output - NOT real captures

Everything in `tests/captures/` is real device output. Nothing here is.

These files exist because every real DvR capture in this repository comes from
the fabric-dojo lab, whose domain never paired: `show dvr members` reports
`1 out of 4` on every node and `show dvr host-entries` reports
`Remote: 0 out of 0`. That is a fault, not how DvR behaves. Testing only against
those captures would pin the pathology and leave the normal case - one node
answering for the whole domain, which is what makes asking a single switch
enough - with no test at all.

So the healthy case is reconstructed, and kept apart so nobody mistakes it for
evidence:

| | |
|---|---|
| Headers, footers, column positions | copied verbatim from the real `fe-01` captures |
| Row shape | follows the real rows |
| What was changed | the member count (`2 out of 2`), and a `Remote: 1 out of 1` row distributed from the peer |

`docs/captures-wanted.md` asks for the real thing: one
`show dvr host-entries` and one `show dvr members` from a Controller in a
working production domain. When that arrives it goes in `tests/captures/` and
this folder should shrink.
