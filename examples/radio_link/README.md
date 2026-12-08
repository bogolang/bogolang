# radio_link

This program plans one microwave hop. It works out the free-space loss, the
first Fresnel zone, the received level and the fade margin. It then estimates
the loss from rain and the availability of the hop, and compares it with a
target. No device is contacted.

Run it from this folder:

```
bogo run radio_link.bogo
bogo test radio_link.bogo
```

To use it on your own hop, change the fields at the top of the class
`RadioLink`: the frequency, the distance, the transmit power, the antenna
gains, the feeder loss and the receiver sensitivity from the radio data sheet.

The rain rate and the latitude depend on where the hop is. The values in the
program (42 mm/h and 45 degrees) are examples only. Take the rain rate R0.01
of your site from the ITU-R P.837 maps or from local records. The result is
an estimate for rain only. It does not count multipath fading, obstruction or
equipment failure.
