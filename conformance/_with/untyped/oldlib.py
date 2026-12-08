"""A plain Python file with no types, as an old package would be (rules 6.5, 6.6, 7.5)."""


class Thing:
    def __init__(self):
        self.items = [1, 2, 3]
        self.name = "box"

    def count(self):
        return len(self.items)

    def __getitem__(self, i):
        return self.items[i]

    def __iter__(self):
        return iter(self.items)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def make():
    return Thing()


def add(a, b):
    return a + b
