"""bulkrun: one read-only show command across many switches.

The replacement for the old toolkit's SSH bulk commander, built on
`fabric_weft` rather than beside it. Two differences that matter:

* **The read-only guard is the library's**, not a list of blocked words kept
  here. Every command goes through `fabric_weft.session`, which refuses
  anything that is not a single read-only command *before* it is sent.
* **`--parse` gives typed records, not scraped text.** The same parsers the
  rest of this suite uses turn the output into a table that can be sorted,
  filtered to the fields you want, and written as CSV - so "which ports are
  down across these 30 switches" is one command and not an afternoon.

Without `--parse` it prints what each switch said, which is still the right
answer for a command no parser covers.
"""
