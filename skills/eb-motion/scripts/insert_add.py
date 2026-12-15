#!/usr/bin/env python3
"""insert_add.py - register a stock / archive / AI / map / screen insert as 30_elements/inserts/I##.json (CONTRACTS inserts).

  python insert_add.py <project> --kind stock|archive|ai_image|ai_video|map|screen --file PATH --source URL --licence "..."
         --anchor-word W00300 [--dur 3.5] [--faces-clear no] [--child no] [--depicts-model no] [--note "..."] [--id I03]
         [--copy]   (copy the file into 30_elements/inserts/ instead of pointing at it)

Hard rules enforced here (refuses to write otherwise):
- child must be "no" for every kind (c_child; never blur instead) - the flag is the maker's declaration, eb-child-guard still checks.
- ai_image / ai_video: depicts_model must be "no" (r118: she is never AI-generated).
- stock: faces_clear must be "no" (r123: crowds far away, hands, backs, silhouettes only).
- licence and source are mandatory (r78); map inserts carry the map data licence (see map_insert.py).
The json also records `checked_by` = [] so eb-child-guard / eb-privacy can append their verdicts.
"""
import argparse, os, shutil, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: F401  (adds ebio path)
import ebio

YES = {"yes", "y", "true", "1"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("project"); ap.add_argument("--kind", required=True, choices=["stock", "archive", "ai_image", "ai_video", "map", "screen"])
    ap.add_argument("--file", required=True); ap.add_argument("--source", required=True); ap.add_argument("--licence", required=True)
    ap.add_argument("--anchor-word"); ap.add_argument("--anchor-clip"); ap.add_argument("--dur", type=float, default=3.5)
    ap.add_argument("--faces-clear", default="no"); ap.add_argument("--child", default="no"); ap.add_argument("--depicts-model", default="no")
    ap.add_argument("--note", default=""); ap.add_argument("--id"); ap.add_argument("--copy", action="store_true")
    ap.add_argument("--attribution", default=None, help="text that must appear on screen (e.g. '© OpenStreetMap contributors')")
    a = ap.parse_args()
    P = ebio.Project(a.project)
    child, faces, model = a.child.lower() in YES, a.faces_clear.lower() in YES, a.depicts_model.lower() in YES
    if child: raise SystemExit("REFUSED: insert shows a child -> it is not used at all (hard stop c_child, never blur)")
    if a.kind.startswith("ai_") and model: raise SystemExit("REFUSED: AI insert depicting the model (r118)")
    if a.kind == "stock" and faces: raise SystemExit("REFUSED: stock with clear faces (r123) - pick crowd far away / hands / backs")
    if not a.licence.strip() or not a.source.strip(): raise SystemExit("REFUSED: licence and source are mandatory (r78)")
    d = P.path("30_elements/inserts"); os.makedirs(d, exist_ok=True)
    have = [f[:-5] for f in os.listdir(d) if f.startswith("I") and f.endswith(".json")]
    iid = a.id or ebio.new_id("I", have)
    f = a.file
    if a.copy:
        dst = os.path.join(d, iid + os.path.splitext(f)[1]); shutil.copy2(f, dst); f = os.path.relpath(dst, P.root)
    elif os.path.isabs(f) and f.startswith(P.root):
        f = os.path.relpath(f, P.root)
    anchor = {"word": a.anchor_word} if a.anchor_word else ({"clip": a.anchor_clip} if a.anchor_clip else {})
    rec = {"id": iid, "kind": a.kind, "file": f, "source": a.source, "licence": a.licence, "anchor": anchor, "dur": a.dur,
           "people": {"faces_clear": faces, "child": False}, "depicts_model": False, "attribution": a.attribution,
           "note": a.note, "checked_by": []}
    p = P.save("30_elements/inserts/%s.json" % iid, rec, schema="insert/1", made_by="eb-motion")
    print(p)


if __name__ == "__main__":
    main()
