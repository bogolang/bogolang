# NETCONF answers of one virtual Junos switch (part 4 of 0.4.0)

These files are answers of one virtual Junos switch, release 26.2R1.7, which names itself ex9214. They were
read in a lab on 2026-12-23, by a user that can only read (`DESIGN.md` 91.21, subsection 27). The files in
`sw1/netconf` were written by `--save-replay` and are read by `--replay` for a device named `sw1`:

| File | What was asked |
|---|---|
| `hello.txt` | the 15 capabilities of the switch: base 1.0 only, no YANG library |
| `get_config_all_da39a3ee.xml` | `get_config()` |
| `get_config_configuration_interfaces_52464dac.xml` | `get_config("configuration/interfaces")` |
| `get_config_configuration_protocols_router_advertisement_8cbcab4a.xml` | a place that holds a switched-off statement |
| `get_config_configuration_snmp_64167358.xml` | a place that is not configured |
| `get_config_configuration_nosuchplace_8231a2cf.xml` | a name the switch does not have: a real `rpc-error` |
| `get_configuration_system_services_8fddb383.xml` | `get("configuration/system/services")` |

`hello-as-sent.txt` is the hello as it came on the wire, up to its end mark and the line feed after it, with
the two XML comments that the switch writes before it. It was read by a small trial script, not by Bogolang.

## What was changed

A script kept outside the repository made the changes, the same way in every file:

- the address and the gateway of the management port, to addresses of 203.0.113.0/24. The other addresses
  were already in the ranges kept for documents;
- the MAC address, to one kept for documents, and the number in the vendor id of the DHCPv6 client;
- the host name, the user, its class, and the names and descriptions of two test instances;
- the public key of the user root and its comment, to a made-up key that is no key;
- the two password hashes, to a made-up text of the same shape.

Nothing else was changed: no element, no attribute, no white space. The line ends are line feeds, as the
switch sent them, so `.gitattributes` keeps the files as they are. These files are never made again.
