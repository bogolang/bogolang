import sys
from setuptools import setup
from mypyc.build import mypycify
mods = sys.argv.pop(1).split(",")
setup(name="proof", ext_modules=mypycify(mods))
