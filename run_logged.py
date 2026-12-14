"""Wrapper for Windows Store Blender, whose launcher detaches and shows no output.
blender-launcher.exe -b --factory-startup --python run_logged.py -- --out out [--video]
Writes everything build_hall.py prints, and any traceback, to run.log next to this file."""
import contextlib
import os
import runpy
import traceback

here = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(here, "run.log"), "w") as log:
    try:
        with contextlib.redirect_stdout(log):
            runpy.run_path(os.path.join(here, "build_hall.py"), run_name="__main__")
    except SystemExit:
        pass
    except Exception:
        traceback.print_exc(file=log)
