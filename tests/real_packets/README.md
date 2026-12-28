# Real packets, scrubbed

These files hold real packets sent by one virtual Junos switch, release Junos 26.2R1.7.
No other device and no other maker is here. A receiver saved what arrived, as it arrived,
with the time it arrived. The files were captured on two days:

- 2026-12-09: syslog over UDP and sFlow counter samples between 07:31 and 07:42 UTC, version
  2c traps between 09:40 and 09:41 UTC;
- 2026-12-16: syslog over TCP between 07:12 and 07:15 UTC, sFlow flow samples between 07:24
  and 07:26 UTC, and sFlow flow samples of unicast frames between 08:17:01 and 08:17:06 UTC.

They are read by `tests/test_real_packets.py`. They are never made again: the private captures
they come from stay outside the repository.

## The files

| File | Lines | What it holds |
|---|---|---|
| `syslog-udp-ipv4-rfc3164.hex.txt` | 23 packets | Syslog in the plain form (RFC 3164), sent over IPv4 |
| `syslog-udp-ipv6-rfc3164.hex.txt` | 23 packets | The same form, sent over IPv6 from a link-local address |
| `syslog-udp-ipv4-rfc5424.hex.txt` | 23 packets | Syslog in the RFC 5424 form, sent over IPv4 |
| `syslog-udp-ipv6-rfc5424.hex.txt` | 23 packets | The same form, sent over IPv6 from a link-local address |
| `syslog-tcp-ipv4-rfc3164.hex.txt` | 18 chunks, 30 messages | Syslog over TCP, plain form, IPv4 |
| `syslog-tcp-ipv6-rfc3164.hex.txt` | 19 chunks, 31 messages | Syslog over TCP, plain form, IPv6 from a link-local address |
| `syslog-tcp-ipv4-rfc5424.hex.txt` | 18 chunks, 31 messages | Syslog over TCP, RFC 5424 form, IPv4 |
| `syslog-tcp-ipv6-rfc5424.hex.txt` | 18 chunks, 30 messages | Syslog over TCP, RFC 5424 form, IPv6 from a link-local address |
| `trap-udp-ipv4-v2c.hex.txt` | 7 packets | SNMP version 2c traps, sent over IPv4 |
| `trap-udp-ipv6-v2c.hex.txt` | 7 packets | The same traps, sent over IPv6 from a link-local address |
| `sflow-udp-ipv4-v5.hex.txt` | 6 datagrams | sFlow version 5 datagrams with counter samples, sent over IPv4 |
| `sflow-udp-ipv4-v5-flow.hex.txt` | 6 datagrams | sFlow version 5 datagrams with flow samples, sent over IPv4 |
| `sflow-udp-ipv4-v5-flow-unicast.hex.txt` | 6 datagrams | sFlow version 5 datagrams with flow samples of unicast frames, sent over IPv4 |

The UDP syslog files hold one message of each kind seen: logins and logouts, command lines,
commits and their comments, sshd lines, cron, a message with no program name
("last message repeated"), a program tag with no process number, and, in the RFC 5424 files,
messages with and without a MSGID and with and without structured data.

The TCP syslog files are streams. Each message is framed by octet counting (RFC 6587, section
3.4.1): its length in digits, one space, then the message, with no line end. The switch used
this framing for every message seen over TCP.

- The two plain-form files start at the first chunk of a connection that the switch opened again
  after the receiver had been stopped. Their first message says
  `Connection to host: ... is successful after #7`. Messages sent while the receiver was down
  were not sent again.
- The two RFC 5424 files are a run of chunks from the middle of a connection. The run starts on
  a message edge. Each holds one message that is split across two chunks, kept as it arrived.
  In the plain-form files every chunk starts on a message edge.
- When `structured-data` was added to the switch, it opened a new connection for the RFC 5424
  form. The connection it had opened before stayed open and kept sending the plain form.

The trap files hold one trap of each kind seen: coldStart, warmStart, linkDown, linkUp,
authenticationFailure, and the Junos configuration change trap twice. One of those two came
from a real commit. The other was sent by `request snmp spoof-trap` and carries filler text.

`sflow-udp-ipv4-v5.hex.txt` holds the first two datagrams, the last datagram before the datagram
sequence number starts again at 0, the first two after it, and the last datagram captured.
Each holds one counter sample with two records: generic interface counters (0,1) and Ethernet
counters (0,2).

`sflow-udp-ipv4-v5-flow.hex.txt` holds six datagrams with flow samples, sampling 1 in 100.
Each flow sample has two records: the raw packet header (0,1) and the extended switch data
(0,1001). The first datagram holds a flow sample and a counter sample together, and its sampled
frame is an ARP request. The others hold one or two flow samples of IPv4 frames sent to the
broadcast address of a ping. Every sampled frame was a broadcast frame.

`sflow-udp-ipv4-v5-flow-unicast.hex.txt` holds six datagrams with flow samples, sampling 1 in 100,
with the same two records in each flow sample. For this test each of two switches on the segment
was given a MAC address of its own on its routed VLAN interface: `02:00:5e:10:00:01` on the
switch that sent sFlow and `02:00:5e:10:00:02` on the other. Every sampled frame is a unicast
IPv4 frame from the other switch (`198.51.100.2`) to this one (`198.51.100.1`), sampled as it
entered the port: echo replies in the first three datagrams (9 samples) and echo requests in the
last three (6 samples). The third datagram holds six flow samples. These frames were addressed to
the switch itself. No frame that passed through the switch to another host was sampled.

Nothing came over IPv6 for sFlow: the switch accepted an IPv6 collector, but no datagram
reached it.

## No version 3 trap

No SNMP version 3 packet is in this folder, scrubbed or not. A version 3 packet is made with
keys, and a real one could help to find them. Tests of part 3 are to build their own version 3
packets with a key made for the test.

## The format

Each file is plain text with LF line ends. The first line starts with `#` and names the format.
Each other line has five fields split by one space:

    <receive time> <transport> <sender address> <sender port> <payload>

- receive time: ISO 8601 in UTC, with milliseconds, as the receiver saw it;
- transport: `udp` or `tcp`;
- sender address and port: the switch;
- payload: in hex, with no IP, UDP or TCP header. For `udp` it is one packet. For `tcp` it is one
  chunk as one read of the receiver returned it, in order; join the chunks of a file to get the
  stream.

The spacing between lines is as captured.
The receiver's clock ran about 16.65 seconds (2026-12-09) and about 24 seconds (2026-12-16,
syslog over TCP) ahead of the switch clock; the gap was not measured for the unicast flow samples.
A test should not read meaning into that gap.

## What was changed

The packets were scrubbed before they were saved here:

- addresses: the switch is `192.0.2.14` and `fe80::db8:1`; the receiver is `192.0.2.13` and
  `fe80::db8:2`; the other host named in the messages is `192.0.2.4`. The link-local addresses
  are made up and come from no real MAC address. The same address is replaced the same way in
  every file;
- one address is also written by the switch as a plain integer, in the SFLOWD_COLLECTOR_INFO
  message; that integer was replaced too;
- the host name is `lab-sw`, the user name is `admin`, and the SNMP community is `public`;
- the SSH key fingerprint, the commit comments (`test change N`) and a routing instance
  name (`INST-1`) were replaced;
- in the sampled frame headers of `sflow-udp-ipv4-v5-flow.hex.txt`, the MAC address of the
  sending switch is `02:00:00:00:00:01`, a made-up, locally administered address; the broadcast
  and all-zero MAC addresses are kept. In `sflow-udp-ipv4-v5-flow-unicast.hex.txt` the MAC
  addresses `02:00:5e:10:00:01` and `02:00:5e:10:00:02` were made up for the test and set on the
  switches; they are kept;
- the addresses `198.51.100.x` and `192.0.2.x` that the switch already used are kept.

Lengths were fixed after each change. A UDP syslog payload simply became longer or shorter. In
the TCP files every octet count was written again, so that each frame is exact, and each chunk
edge stays where it was: on a message edge, or at the same place inside the split message. In
the traps, every BER length that holds a changed value was written again in its shortest form:
the OCTET STRING and each SEQUENCE around it. In sFlow only the agent address and the MAC
addresses changed (in the unicast file, the agent address only), with the same width, so no
length moved.

Nothing else was changed: priorities, time stamps, process numbers, uptimes, counters,
request IDs, OIDs and sequence numbers are as the switch sent them.
