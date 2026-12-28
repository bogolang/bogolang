# What `mail` of 0.3.0 handed to the mail server

Captured at commit `fd896d3`, before any code of step 7b of 0.4.0 (`DESIGN.md` 91.24, section 9), by `capture.py` in this
folder. **Never made again.** `NAME.eml` holds the bytes of one mail, with the boundary and the `Message-ID` covered.
`today.json` holds the printed texts, the sentences of the errors and the record rows. Every address, login and password
is made up. The files are compared byte for byte, so `.gitattributes` keeps their line ends. They are read by
`tests/test_mail_draft_run_independent.py`.
