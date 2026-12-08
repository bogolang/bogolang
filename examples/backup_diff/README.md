# backup_diff

Takes a fresh backup of the running configuration of each device in `devices.csv` and compares
it with the earlier backup of the same device in the folder `backups`. Each changed line is
shown with its section in front (`interface Gi1/0/3 / shutdown`), so a line that only moved, or
the byte count IOS writes on top, is not shown as a change.

Run it on the saved outputs in `saved`, with no device:

```
bogo run --replay saved backup_diff.bogo
bogo test backup_diff.bogo
```

To use it on your own network:

- Put your devices in `devices.csv` and one earlier backup per device in `backups`, named
  `DEVICE.cfg`.
- Store a login once with `bogo login default`.
- Run it without `--replay`: then it really connects to each device over SSH.
- Add the word `save` after the file name to keep the fresh backups in place of the old ones:
  `bogo run backup_diff.bogo save`. Without it, nothing is written.
- A backup holds secrets of the device. Keep the folder `backups` as carefully as the devices.
