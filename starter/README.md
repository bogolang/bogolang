# Bogolang starter

Bogolang is a programming language for network and telecommunications engineers, built on
Python.

Bogolang is a language, not a package of Python. It carries its own Python engine and is put in place
by an installer, for Windows and for Linux (64-bit x86). This small package fetches that
installer and runs it:

```
pip install bogolang
bogolang-install
```

`bogolang-install` reads the newest release, downloads the installer of your system, checks
its SHA-256 sum against the published one, and starts it. It uses the standard library of
Python only. After the installer has run, this package is no longer needed:

```
pip uninstall bogolang
```

Bogolang does not use the Python that ran `pip`, and does not disturb it.

To use a copy of the releases inside a company, give its address:

```
BOGO_RELEASES=https://files.example.net/bogolang bogolang-install
```

Licence: MIT.
