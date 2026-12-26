"""network-helper-toolz: helper tools for an Extreme Fabric Engine estate.

One CLI, `nh`, with a tool per subcommand and one shared core. The tools read
switches and produce reviewable artefacts; nothing here ever changes a device.

Read-only is not this suite's promise to keep - it is `fabric_weft.session`'s,
which guards every command at the choke point. This package never sends a
command any other way.
"""

__version__ = "0.1.0"
