# watch_alert

This program shows `watch` and `alert when`. First it watches the packet loss
to two hosts for 3 seconds. Then it pings them each second in an `every`
block, and raises an alert for a host whose loss stays above 5 percent for 2
seconds. A raised alert clears once when the loss comes back down.

Run it from this folder, on the saved answers in `saved`:

```
bogo run --replay saved watch_alert.bogo
bogo test watch_alert.bogo
```

With `--replay saved` no ping is sent. A replay gives the same answer to every
ping of a host, so the second host stays at 50 percent loss: its alert is
raised and never cleared. The saved answers were written by hand, and the
addresses are documentation addresses.

To use it on your own network, put your hosts in `hosts`, and set `limit` and
`hold` (a real alert usually waits minutes, not seconds). Remove `turns` and
its `break` to run until Ctrl+C. Without `--replay` the program really sends
pings. In place of `print`, an alert can post to a chat tool with `webhook`.
