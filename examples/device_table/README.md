# device_table

Reads the devices from `devices.csv`, opens a read-only session to each one (four at a time),
and runs `show version`. The answer is read as a table with `.table()`, and the program prints
one line per device: model, software version, uptime in days, and a note when a device
restarted in the last day.

Run it on the saved outputs in `saved`, with no device:

```
bogo run --replay saved device_table.bogo
bogo test device_table.bogo
```

To use it on your own network:

- Put your devices in `devices.csv`: the columns `name` and `ip` are needed, `platform`, `role`
  and `site` are optional. Or give another file: `bogo run device_table.bogo my_devices.csv`.
- Store a login once with `bogo login default`.
- Run it without `--replay`: then it really connects to each device over SSH.
- `bogo run --save-replay saved device_table.bogo` keeps the real outputs for a later replay.
