# report_chart

This program takes a day of hourly readings of one uplink, prints them as a
table and finds the busy hours. It writes the readings to an Excel file, draws
a bar chart of the peak traffic, and fills an HTML report with the figures,
the chart and the table. The readings are invented. No device is contacted
and no mail is sent.

Run it from this folder:

```
bogo run report_chart.bogo
bogo test report_chart.bogo
```

The files go to the folder `out`: `readings.xlsx`, `peak.png` and
`report.html`.

To use it on your own network, fill the list `readings` from your own data,
for example from a CSV file or from `snmp_get`, and set `link`, `capacity`
and `limit`. The report layout is in `template.html`. A hole is written
`{name}`. A real brace, as in the style sheet, is written twice: `{{` and `}}`.
A Word report works the same way from a `.docx` template.
