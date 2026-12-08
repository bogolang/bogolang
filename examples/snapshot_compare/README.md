# snapshot_compare

Takes a snapshot of each device (routes, CDP neighbours, interfaces, configuration) before a
maintenance and saves it in the folder `before`. After the work it takes new snapshots and
prints what moved on each device, then one summary table. Uptimes and hold times are not
counted as changes.

The two moments need two sets of answers, so there are two replay folders: `saved_before`
holds the answers before the work, `saved` the answers after it. The folder `before` already
holds the snapshots taken from `saved_before`, so the second command works alone.

```
bogo run --replay saved_before snapshot_compare.bogo before
bogo run --replay saved snapshot_compare.bogo
bogo test snapshot_compare.bogo
```

To use it on your own network:

- List your devices in `devices.csv` (name, ip, platform).
- Before the work, run `bogo run snapshot_compare.bogo before`. After it, run
  `bogo run snapshot_compare.bogo`.
- Without `--replay` it really connects to each device over SSH, with the login stored by
  `bogo login`. The sessions are read-only.
- A snapshot file holds the configuration of the device. Keep it as carefully as a backup.
