# address_plan

Gives each new site the next free subnet of the size it needs, and a /30 link to the hub,
from one block. Then it checks a few subnets that other teams asked for, and prints the space
still free as the fewest subnets. No device is contacted.

```
bogo run address_plan.bogo
bogo test address_plan.bogo
```

To use it on your own network:

- Put your block in `block` and the subnets already in use in `in_use`.
- List your sites in `sites`, each with the prefix length its users need.
- Put the block for hub links in `links`, and the subnets to check in `requests`.
