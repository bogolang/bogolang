from units import Power, Gain, Rate
level = Power(-18.5)
m: Gain = level - Power(-21.0)
after: Power = level - Gain(3.0)
speed = Rate(20e6) + Rate(5e6)
