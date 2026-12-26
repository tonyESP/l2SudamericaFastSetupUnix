"""l2items: own inventory, warehouse and recipes of the player's characters (docs/architecture/specs/l2items.md).

Passive and read-only (AGENTS.md 4.1, third exception): the game-server traffic is captured by dumpcap, decrypted in
memory and reduced to the closed whitelist of protocol.PARSED_OPCODES; only the result is stored, in data/ (never
in git). Pure core (pcap, tcpflow, protocol, tracker, craft, catalog, views) and imperative edge (store, web,
service, __main__). Run as `PYTHONPATH=scripts python3 -m l2items ...` (the launcher does it).
"""
