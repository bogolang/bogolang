import time, importlib.util, sys, units
print("compiled:", units.__file__.endswith(".pyd"))
spec = importlib.util.spec_from_file_location("units_py", "units.py"); m = importlib.util.module_from_spec(spec); sys.modules["units_py"] = m; spec.loader.exec_module(m)
for mod, label in ((m, "python"), (units, "compiled")):
    t = time.perf_counter(); r = mod.total_loss(2_000_000); print(label, f"{time.perf_counter() - t:.3f}s", r)
print("margin:", units.margin(units.Power(-18.5), units.Power(-21.0)).db)
