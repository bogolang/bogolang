# Lab answers of two IOS-XE routers (part 1 of 0.4.0)

These files are the answers of two virtual IOS-XE routers, `R1` and `R2`, of release 26.02.1
(as their CDP and LLDP answers print it), read in a lab on 2026-12-09. The rules of the second half
of part 1 of 0.4.0 rest on them: the list of IPv6 interfaces, the configuration object and the
neighbours (`DESIGN.md` 91.10, section 14). The IPv6 route answers of the same lab are in
`tests/routes6_golden/lab` (`DESIGN.md` 91.7) and are not copied here.

Each file is named as a `--replay` read looks for it (`device._slug` of the command, then
`.txt`), one folder per router. The bytes are those the router sent, with its line ends
(`\r\n`, and `\r\r\n` where the router printed it), so `.gitattributes` keeps them as they are
(`-text`).

## What was changed from the answers as read

- The first line (the echo of the command) and the last line (the prompt) are removed, as a
  live session removes them. No other line of an answer is removed or added.
- One IPv4 address outside the ranges kept for documents, on the management interface of `R1`,
  is replaced by an address of 203.0.113.0/24, the same one in each file where it appears. The
  spaces after it are shortened so that the columns keep their place. Every other IPv4 address
  was already in 192.0.2.0/24 or 198.51.100.0/24. Netmasks are left as they are.
- No IPv6 address had to change: all are in 2001:db8::/32 or are link-local.
- `show_running_config.txt` holds the `interface` blocks only (each `interface` line and the
  indented lines under it). Every other part of the configuration was cut: the host name and
  the domain name, the local user line with its password hash, the name of the SSH key pair,
  the VRF definitions, the routing process, the static routes (one of them named a gateway
  outside the ranges kept for documents), the HTTP, TFTP, FTP and telnet settings, the console
  and terminal lines, and the `!` lines between blocks. No interface block held a key,
  password, secret or community.
- Kept as they are: the router names `R1` and `R2` and their names under `lab.example` (a name
  kept for documents), interface names and descriptions, the lab MAC addresses `aabb.cc00.xxxx`,
  and the release words of the maker.

The copy was checked after masking: every IPv4 address is in a range kept for documents or is
a netmask, every IPv6 address is in 2001:db8::/32 or `fe80::/10`, and no secret, user name,
host name outside `lab.example`, serial number or private word is left. These files are never
made again.

## `vrf6/SW1`

`vrf6/SW1`: answers of a virtual Junos switch, 26.2R1.7, lab look of 2026-12-14, masked by the rules of
`DESIGN.md` 91.10 section 14 as extended by P7a (multicast tokens kept); the echo, the blank line and the
prompt line cut. Four answers of `show route active-path table NAME | display xml`: `BOGO-A.inet.0`
(two routes), `BOGO-A.inet6.0` (no table and no error: the instance has no IPv6 table), `BOTH46.inet.0`
(one route) and `BOTH46.inet6.0` (three routes, `ff02::2/128` among them). The device is named `SW1`
here, the folder `--replay` reads. Their line ends are `\r\n`, as read. No address had to change. These
files are never made again.

## `vrf6/R1`

`vrf6/R1/show_ipv6_interface_brief.txt`: a virtual IOS-XE router, 26.02.1, lab look of 2026-12-14, masked by 91.10 section 14.
The echo and the prompt are cut; its line ends are `\r\n`, as read; no address had to change. It shows the state
`[up/down]` (line 27), read by V19 since V19a (`DESIGN.md` 91.10, D77). This file is never made again.

`vrf6/R1/show_ipv6_interface_brief_v19b.txt`: the same router, 26.02.1, lab look of 2026-12-15, added by V19b
(`DESIGN.md` 91.17). Masked by the rules of 91.10 section 14 with a script kept outside the repository: the echo
and the prompt are cut; its line ends are `\r\n`, as read; no IPv4 token, 16 IPv6 tokens, all in `2001:db8::/32`
or `fe80::/10`, so no address had to change. It shows the state `[down/down]` three times: `BDI61` with a
link-local and a global address (line 15), `Virtual-Access1` and `Virtual-Template61` with `unassigned` (lines 27
and 29). Its name is not the name `--replay` reads, so it never takes the place of the file above. This file is
never made again.

## The files of step 1f-b (a VRF with IPv6 only)

Added on 2026-12-15 (`DESIGN.md` 91.16, section 4), from the same lab look of 2026-12-14, masked by a script
by the rules of 91.10 section 14 with the additions of 91.16 section 4. The echo line is cut; on Junos every
line after `</rpc-reply>` is cut too: the blank line, the prompt line, and, in the answer for
`NOSUCH.inet.0` only, 85 lines that the switch wrote to its console (`Auto Image Upgrade: ...`); no line
inside the XML was removed. Line ends are `\r\n`, as read. No IPv4 address had to change. IPv6 multicast
tokens (`FF00::/8` in the IOS-XE answer for `V6ONLY`, `ff02::2/128` in the two Junos answers for
`V6ONLY.inet6.0`) are kept as they are: they name no device (R-FB12, ruled by the orchestrator, confirmed
by the owner on 2026-12-15).

- `vrf6/R1`: the IOS-XE router, 26.02.1. `show_vrf.txt` (a VRF `V6ONLY` with the protocols `ipv6` alone,
  and `NOAF` with none); the answers of `show ip route vrf X` and `show ipv6 route vrf X` for `V6ONLY`
  (the IPv4 sentence, then a table of four IPv6 routes), `NOAF` and `NOSUCH` (the two "does not exist"
  sentences each).
- `vrf6/R1-lower/R1`: the same router asked `v6only`, the name in other letters: the two "does not exist"
  sentences, naming `v6only`. A folder of its own, since `V6ONLY` and `v6only` share one saved file name.
- `vrf6/SW1`: the Junos switch, 26.2R1.7. `show_route_instance_display_xml.txt` (the instance `V6ONLY`
  with the table `V6ONLY.inet6.0` only); `V6ONLY.inet.0` (no table and no error), `V6ONLY.inet6.0` (four
  routes); `NOSUCH.inet.0` and `NOSUCH.inet6.0` (the error `No routing tables matching specification.`).
- `vrf6/SW1-lower/SW1`: the switch asked `v6only.inet.0` (no table and no error) and `v6only.inet6.0`
  (the table, named `V6ONLY.inet6.0`).

These files are never made again.
