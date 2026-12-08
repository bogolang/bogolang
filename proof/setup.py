from setuptools import setup
from mypyc.build import mypycify
exts = mypycify(["netcalc.py"])
for e in exts:
    # mypyc assumes Microsoft's compiler on Windows; give Zig (clang) its own options
    e.extra_compile_args = ["-O2", "-DMS_WIN64", "-Wno-unused-function", "-Wno-unused-label", "-Wno-unused-variable"]
setup(name="netcalc", ext_modules=exts)
