# syslog_listener

This program listens for syslog messages from two devices. An `on syslog`
block in the body of the class counts each event by device and severity, and
prints the events of severity 3 (error) or worse. At the end the program
prints what the listener received and the counts.

Run it from this folder, on the saved events in `saved`:

```
bogo run --replay saved syslog_listener.bogo
bogo test syslog_listener.bogo
```

With `--replay saved` no port is opened. The events are read from
`saved/listen/syslog.txt`, and `listen()` returns when all of them are
handled. One saved event comes from a sender that is not in `devices`, so it
is counted as "from other senders" and not handled. The events were written by
hand, and the names and addresses are invented.

To use it on your own network, put your devices in `devices` and point their
syslog at this computer, UDP port 5514. Without `--replay` the program really
opens UDP port 5514 on every address of the computer, IPv4 and IPv6, and listens for one
minute (`listen(1min)`). The firewall of the computer must let the packets in.
Port 514, the usual syslog port, needs an administrator on most systems.
