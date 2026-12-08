# audit_rules

Checks five house rules (SSH only on the vty lines, encrypted passwords, a log server, an NTP
server, a description on every port in use) against the saved configurations of three
devices. It prints a table of the checks that failed, with the test that was false. No device
is contacted.

```
bogo run audit_rules.bogo
bogo test audit_rules.bogo
```

To use it on your own network:

- List your devices in `devices.csv` (name, ip, platform, role).
- Put a saved configuration of each one in `configs`, named `<name>.cfg`, such as your
  nightly backups.
- Write your own rules. Each line under `rule` is one test that must be true.
- Without `configs="configs"`, `audit()` reads each device itself over SSH: it really
  connects, with the login stored by `bogo login`.
