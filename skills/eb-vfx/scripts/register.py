#!/usr/bin/env python3
"""register.py - turn an approved composite.py output dir into 30_elements/vfx/V##/spec.json (no re-render).

  register.py <composite out dir> --project <proj> --vfx-id V01 --anchor-word W00123 [--object ".."] [--contact table]
              [--recipe ..] [--text ..] [--asset-kind ..] [--asset-source ..] [--asset-licence ..] [--sfx X014]
Uses the args stored in <out>/stats.json; anything given here overrides them.
"""
import argparse, glob, json, os, sys
from types import SimpleNamespace
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import composite

ap = argparse.ArgumentParser(); ap.add_argument("out"); ap.add_argument("--project", required=True); ap.add_argument("--vfx-id", required=True)
for k in ["anchor-word", "object", "contact", "recipe", "text", "asset-kind", "asset-source", "asset-licence", "sfx"]:
    ap.add_argument("--" + k)
a = ap.parse_args()
st = json.load(open(os.path.join(a.out, "stats.json")))
args = dict(st["args"]); args["out"] = a.out
for k, v in vars(a).items():
    if v is not None and k != "out": args[k] = v
ns = SimpleNamespace(**args)
render = (glob.glob(os.path.join(a.out, "render.mov")) + glob.glob(os.path.join(a.out, "render.mp4")))[0]
s, e = ns.range
composite.write_spec(ns, st["summary"], render, s, e)
