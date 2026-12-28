"""Shared machinery: inventory, runners, collection, facts, reporting.

A tool under `telltale.tools` is expected to own its own subject matter - which
commands to send, what counts as a pass - and to take everything else from here,
so the suite has one inventory format, one run-directory layout and one report
style rather than one per tool.
"""
