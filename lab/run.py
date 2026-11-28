"""Run any repo script with the contact line from dist/:  python lab/run.py eval/crosscheck.py CAT"""
import runpy
import sys

from common import setup

setup()
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
