# reach_hosts

Pings four hosts at the same time with `ping_all` and prints one table: packets back, loss,
average time, jitter, and one word per host (ok, LOSS, SLOW or DOWN). Then it traces the path
to one host and scans a small network for the addresses that answer.

Run it on the saved answers in `saved`, with no network:

```
bogo run --replay saved reach_hosts.bogo
bogo test reach_hosts.bogo
```

To use it on your own network:

- Put your own addresses in `hosts`, `far` and `lan` at the top of the class.
- Set `slow` to the time you call slow on your links.
- Run it without `--replay`: then it really sends pings and probes.
- `bogo run --save-replay saved reach_hosts.bogo` keeps the real answers for a later replay.
