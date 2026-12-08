def ip_to_int(s: str) -> int:
    a, b, c, d = s.split(".")
    return (int(a) << 24) | (int(b) << 16) | (int(c) << 8) | int(d)


def count_in_subnet(addrs: list[str], net: int, prefix: int) -> int:
    mask: int = (0xFFFFFFFF << (32 - prefix)) & 0xFFFFFFFF
    n: int = 0
    for s in addrs:
        if ip_to_int(s) & mask == net:
            n += 1
    return n


def checksum(n: int) -> int:
    total: int = 0
    i: int = 0
    while i < n:
        total = (total + i * i) % 65521
        i += 1
    return total
