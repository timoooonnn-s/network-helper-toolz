"""dns: resolve a lot of names or addresses, from wherever the list lives.

The rewrite of the one tool in networking-toolkit that actually got used. What
it could not do, and this does:

* take the list from a **file, a pipe, the command line, a CIDR, or the
  inventory** - instead of only a comma-separated string typed at a prompt
* expand a **CIDR** into a reverse sweep, which is how you find out what is
  actually registered in a subnet
* resolve **in parallel**, because 250 serial lookups with a 5-second timeout
  is twenty minutes
* report **every** address a name has. The old tool used `gethostbyname`,
  which returns one IPv4 address and silently hides round-robin and multi-A
  records - a defect rather than a missing feature, so it is fixed here.

Standard library only, so it runs anywhere.
"""
