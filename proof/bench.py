import time, netcalc, netcalc_py
print("compiled module file:", netcalc.__file__)
addrs = [f"10.{i % 250}.{(i * 7) % 250}.{(i * 13) % 250}" for i in range(400_000)]
net = netcalc_py.ip_to_int("10.20.0.0")
for name, fn in (("count_in_subnet", lambda m: m.count_in_subnet(addrs, net, 16)), ("checksum", lambda m: m.checksum(5_000_000))):
    t = time.perf_counter(); a = fn(netcalc_py); tp = time.perf_counter() - t
    t = time.perf_counter(); b = fn(netcalc); tc = time.perf_counter() - t
    assert a == b, (a, b)
    print(f"{name}: python {tp:.3f}s  compiled {tc:.3f}s  x{tp / tc:.1f}  same result: {a == b}")
