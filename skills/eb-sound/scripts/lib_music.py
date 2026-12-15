#!/usr/bin/env python3
"""Music library at ~/Editor/library/music/ with index.json (licence + source per track, beat grid, vocals check).

usage:
  lib_music.py add-commons "File:Komiku - 12 - Bicycle.ogg" --genres g_travel --mood light,happy [--id mu_001]
  lib_music.py add-oga <opengameart-slug> --genres g_travel --mood chill [--file-index 0]
  lib_music.py analyze [--id mu_001] [--force]     # duration, LUFS, bpm, beats (librosa), vocals check (BS-Roformer)
  lib_music.py list [--genre g_travel] [--mood chill] [--ok-only]
  lib_music.py endings [--id mu_009]                 # ending type per track: decay | button | loop (2026-11-22)
Rules (r60, r78): a track is added ONLY with a machine-read licence of exactly CC0 / Public Domain (no attribution
needed); anything else is refused. Vocals check: tracks with vocals are marked usable:false.
"""
import os, sys, json, argparse, urllib.request, urllib.parse, datetime, re, subprocess
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import snd

LIB = os.path.join(snd.EDITOR, "library", "music")
INDEX = os.path.join(LIB, "index.json")
SCRATCH = "/Volumes/CLAUDE/3_Work/scratch/eb-sound/lib_analysis"
UA = {"User-Agent": "eb-sound/1.0 (OFTV editor library builder)"}
OK_LICENCES = {"CC0", "Public domain", "PD", "CC0 1.0"}
# vocals gate, measured 2026-11-21 on the starter set (see SKILL.md "Tested on"): vocal stem energy vs full mix
VOCAL_RATIO_DB_MAX = -15.0      # median vocals-stem minus mix over loud frames. Controls 2026-11-22: speech mixed into mu_001 at 0 LU -> -4.6 dB / share 0.70, at -10 LU -> -13.7 / 0.33 (both caught), at -20 LU -> -25.3 / 0.01 (missed); instrumental tracks -92..-101 dB, share 0-0.09
VOCAL_ACTIVE_SHARE_MAX = 0.20   # share of frames where vocals stem is within 10 dB of the mix


def load():
    if os.path.exists(INDEX): return json.load(open(INDEX, encoding="utf-8"))
    return {"schema": "music_library/1", "made_by": "eb-sound", "licence_policy": "CC0/PD only, source page + licence url recorded per track; anything unclear is not added",
            "tracks": []}


def save(ix):
    ix["saved"] = datetime.datetime.now().isoformat(timespec="seconds"); os.makedirs(LIB, exist_ok=True)
    json.dump(ix, open(INDEX + ".tmp", "w", encoding="utf-8"), ensure_ascii=False, indent=1); os.replace(INDEX + ".tmp", INDEX)


def next_id(ix):
    n = max([int(t["id"][3:]) for t in ix["tracks"]] or [0]) + 1
    return "mu_%03d" % n


def slugify(s): return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")[:50]


def download(url, path):
    import time, urllib.error
    for i in range(6):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=120) as r, open(path + ".part", "wb") as f: f.write(r.read())
            os.replace(path + ".part", path); return
        except urllib.error.HTTPError as e:
            if e.code != 429 or i == 5: raise
            time.sleep(20 * (2 ** i)); print("  429, retry", i + 1, flush=True)


def add_track(ix, entry, url, ext):
    if entry["licence"] not in OK_LICENCES:
        raise SystemExit("REFUSED %s: licence %r is not CC0/PD (r78)" % (entry["title"], entry["licence"]))
    for t in ix["tracks"]:
        if t.get("download_url") == url: print("already in library:", t["id"]); return t
    entry["id"] = entry.get("id") or next_id(ix)
    fn = "%s_%s%s" % (entry["id"], slugify(entry["title"]), ext)
    download(url, os.path.join(LIB, fn))
    entry["file"] = "library/music/" + fn; entry["download_url"] = url
    entry["added"] = datetime.date.today().isoformat(); entry["has_vocals"] = None; entry["usable"] = None
    ix["tracks"].append(entry); save(ix); print("added", entry["id"], fn); return entry


def cmd_add_commons(a):
    from commons_meta import info
    m = info([a.title])[0]
    lic = m["licence"]
    e = {"title": m["title"][5:].rsplit(".", 1)[0], "artist": re.sub("<[^>]+>", "", m["artist"] or "").strip(), "source": "Wikimedia Commons",
         "source_url": m["page"], "licence": lic, "licence_url": m["licence_url"], "attribution_required": m["attribution_required"],
         "origin": re.sub("<[^>]+>", " ", m["credit"] or "").strip(), "genres": a.genres.split(","), "mood": a.mood.split(","), "id": a.id}
    if str(m["attribution_required"]).lower() not in ("false", "none", ""):
        raise SystemExit("REFUSED: attribution required")
    add_track(ix := load(), e, m["url"].split("?")[0], os.path.splitext(m["url"].split("?")[0])[1])


def cmd_add_oga(a):
    from oga_meta import meta
    m = meta(a.slug)
    if m["licences"] != ["CC0"]: raise SystemExit("REFUSED %s: licences %s (need exactly CC0)" % (a.slug, m["licences"]))
    audio = [f for f in m["files"] if f["type"].startswith("audio/") or f["type"].endswith("flac")]
    if not audio: raise SystemExit("no audio file on page")
    f = audio[a.file_index]
    e = {"title": m["title"], "artist": m["author"], "source": "OpenGameArt.org", "source_url": m["page"], "licence": "CC0",
         "licence_url": (m["licence_urls"] or ["http://creativecommons.org/publicdomain/zero/1.0/"])[0], "attribution_required": False,
         "author_notice": m["notice"], "page_note": m["body"][:200], "genres": a.genres.split(","), "mood": a.mood.split(","), "id": a.id}
    url = urllib.parse.unquote(f["url"]); ext = os.path.splitext(url)[1]
    add_track(load(), e, f["url"], ext)


def vocals_check(path, tag):
    """Separate with BS-Roformer; measure vocal stem vs mix. Instrumental leads leak a little -> thresholds measured."""
    from sep import separate
    os.makedirs(SCRATCH, exist_ok=True)
    full = os.path.join(SCRATCH, tag + "_full.wav"); wav = os.path.join(SCRATCH, tag + ".wav")
    if not os.path.exists(full): snd.ff_extract(path, full, 44100, 2)
    if not os.path.exists(wav):   # 3 x 20 s excerpts (25 %, 50 %, 75 % of the track) = 60 s to separate (load on this Mac)
        import soundfile as sf
        y, sr0 = sf.read(full, dtype="float32", always_2d=True); n = len(y); W = 20 * sr0
        parts = [y[max(0, int(n * q) - W // 2):max(0, int(n * q) - W // 2) + W] for q in (0.25, 0.5, 0.75)] if n > 3 * W else [y]
        sf.write(wav, np.concatenate(parts), sr0)
    voc, ins = separate(wav, os.path.join(SCRATCH, tag + "_sep"))
    x, sr = snd.read(wav); v, _ = snd.read(voc)
    n = min(len(x), len(v)); x, v = x[:n], v[:n]
    H = int(sr * 0.1)
    fx = 10 * np.log10(np.add.reduceat(x ** 2, np.arange(0, n, H)) / H + 1e-12)
    fv = 10 * np.log10(np.add.reduceat(v ** 2, np.arange(0, n, H)) / H + 1e-12)
    loud = fx > np.percentile(fx, 20)
    ratio = float(np.median(fv[loud] - fx[loud])); share = float(np.mean((fv[loud] - fx[loud]) > -10))
    return {"vocal_ratio_db": round(ratio, 1), "vocal_active_share": round(share, 3), "excerpt_s": round(n / sr, 1),
            "has_vocals": bool(ratio > VOCAL_RATIO_DB_MAX or share > VOCAL_ACTIVE_SHARE_MAX), "stem": voc}


def cmd_add_archive(a):
    """archive.org item: licence taken from the item's machine-readable 'licenseurl' (must be CC0 / publicdomain)."""
    m = json.load(urllib.request.urlopen(urllib.request.Request("https://archive.org/metadata/" + a.item, headers=UA), timeout=60))
    md = m["metadata"]; lu = md.get("licenseurl") or ""
    if "publicdomain/zero" not in lu and "publicdomain/mark" not in lu:
        raise SystemExit("REFUSED %s: licenseurl %r is not CC0/PD" % (a.item, lu))
    f = next((x for x in m["files"] if x["name"] == a.file), None)
    if not f: raise SystemExit("file not in item: " + a.file)
    title = re.sub(r"^.*? - \d+ - ", "", os.path.splitext(a.file)[0].replace("_", " ")).strip()
    e = {"title": title, "artist": md.get("creator") if isinstance(md.get("creator"), str) else ", ".join(md.get("creator") or []),
         "source": "Internet Archive", "source_url": "https://archive.org/details/%s" % a.item, "album": md.get("title"),
         "licence": "CC0", "licence_url": lu, "attribution_required": False, "genres": a.genres.split(","), "mood": a.mood.split(","), "id": a.id}
    add_track(load(), e, "https://archive.org/download/%s/%s" % (a.item, urllib.parse.quote(a.file)), os.path.splitext(a.file)[1])


def cmd_analyze(a):
    import librosa
    ix = load()
    for t in ix["tracks"]:
        if a.id and t["id"] != a.id: continue
        if t.get("bpm") and t.get("vocals_check") and not a.force: continue
        p = os.path.join(snd.EDITOR, t["file"]); print("analyze", t["id"], t["title"], flush=True)
        y, sr = librosa.load(p, sr=22050, mono=True)
        t["dur"] = round(len(y) / sr, 2)
        tempo, beats = librosa.beat.beat_track(y=y, sr=sr, units="time")
        onset = librosa.onset.onset_strength(y=y, sr=sr)
        t["bpm"] = round(float(np.atleast_1d(tempo)[0]), 1)
        bfile = t["file"].rsplit(".", 1)[0] + ".beats.json"
        # downbeat guess: strongest onset phase over groups of 4
        bt = np.asarray(beats); st = onset[np.clip(librosa.time_to_frames(bt, sr=sr), 0, len(onset) - 1)] if len(bt) else []
        phase = int(np.argmax([np.mean(st[k::4]) for k in range(4)])) if len(bt) >= 8 else 0
        json.dump({"schema": "beats/1", "made_by": "eb-sound", "track": t["id"], "bpm": t["bpm"], "beats": [round(float(b), 3) for b in bt],
                   "downbeats": [round(float(b), 3) for b in bt[phase::4]], "method": "librosa.beat_track 22050 Hz; downbeat = strongest onset phase of 4"},
                  open(os.path.join(snd.EDITOR, bfile), "w"), indent=1)
        t["beat_grid"] = bfile
        wav = os.path.join(SCRATCH, t["id"] + "_full.wav"); os.makedirs(SCRATCH, exist_ok=True)
        if not os.path.exists(wav): snd.ff_extract(p, wav, 44100, 2)
        m = snd.ebur_ffmpeg(wav); t["lufs"], t["tp"], t["lra"] = m["I"], m["TP"], m["LRA"]
        # energy curve (1 s) -> sections for mood changes
        rms = librosa.feature.rms(y=y, frame_length=sr, hop_length=sr)[0]
        t["energy_1s_db"] = [round(float(20 * np.log10(r + 1e-9)), 1) for r in rms]
        vc = vocals_check(p, t["id"]); t["vocals_check"] = {k: v for k, v in vc.items() if k != "stem"}
        t["has_vocals"] = vc["has_vocals"]; t["usable"] = (not vc["has_vocals"]) and t["licence"] in OK_LICENCES
        save(ix); print("  bpm %s dur %s LUFS %s vocals %s" % (t["bpm"], t["dur"], t["lufs"], vc), flush=True)


def classify_ending(path):
    """How a track ends (for 'end on a musical ending, not a hard stop'). 100-ms RMS of the last 20 s:
    decay  = level falls >= 12 dB over the last 6 s before the audio ends (natural fade / ritardando) -> back-time it;
    button = body level until a final hit, then a ring-out >= 20 dB within 2 s -> back-time it;
    loop   = still within 6 dB of the body in the last 300 ms (the file just stops) -> needs a bar-end fade (>= 2.5 s)."""
    tmp = os.path.join(SCRATCH, os.path.basename(path) + "_end.wav"); os.makedirs(SCRATCH, exist_ok=True)
    if not os.path.exists(tmp): snd.ff_extract(path, tmp, 22050, 1)
    x, sr = snd.read(tmp); H = sr // 10; n = len(x) // H * H
    e = 10 * np.log10(np.mean(x[:n].reshape(-1, H).astype(np.float64) ** 2, 1) + 1e-14)
    body = float(np.median(e[max(0, len(e) - 200):max(1, len(e) - 60)])) if len(e) > 80 else float(np.median(e))
    alive = np.flatnonzero(e > body - 45); end_i = int(alive[-1]) + 1 if len(alive) else len(e)
    last3 = float(np.mean(e[max(0, end_i - 3):end_i])); drop6 = body - float(np.mean(e[max(0, end_i - 10):end_i]))
    tail = 0.0
    if last3 > body - 6: typ = "loop"
    else:
        k = end_i - 1
        while k > 0 and e[k] < body - 6: k -= 1
        tail = round((end_i - 1 - k) / 10, 1)
        typ = "button" if tail <= 2.0 and body - float(np.min(e[k:end_i])) >= 20 else ("decay" if drop6 >= 12 or tail > 2.0 else "loop")
    return {"type": typ, "end_s": round(end_i / 10, 1), "tail_s": tail, "body_db": round(body, 1), "last_300ms_db": round(last3, 1)}


def cmd_endings(a):
    ix = load()
    for t in ix["tracks"]:
        if a.id and t["id"] != a.id: continue
        t["ending"] = classify_ending(os.path.join(snd.EDITOR, t["file"]))
        print(t["id"], t["title"][:30], t["ending"], flush=True)
    save(ix)


def cmd_list(a):
    for t in load()["tracks"]:
        if a.genre and a.genre not in t["genres"]: continue
        if a.mood and a.mood not in t["mood"]: continue
        if a.ok_only and not t.get("usable"): continue
        print("%s  %-38s %-22s %-6s bpm %-6s %6ss vocals=%s usable=%s %s" % (t["id"], t["title"][:38], (t["artist"] or "")[:22], t["licence"], t.get("bpm"),
              t.get("dur"), t.get("has_vocals"), t.get("usable"), ",".join(t["mood"])))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); sp = ap.add_subparsers(dest="cmd")
    s = sp.add_parser("add-commons"); s.add_argument("title"); s.add_argument("--genres", required=True); s.add_argument("--mood", required=True); s.add_argument("--id")
    s = sp.add_parser("add-oga"); s.add_argument("slug"); s.add_argument("--genres", required=True); s.add_argument("--mood", required=True); s.add_argument("--id"); s.add_argument("--file-index", type=int, default=0)
    s = sp.add_parser("add-archive"); s.add_argument("item"); s.add_argument("file"); s.add_argument("--genres", required=True); s.add_argument("--mood", required=True); s.add_argument("--id")
    s = sp.add_parser("analyze"); s.add_argument("--id"); s.add_argument("--force", action="store_true")
    s = sp.add_parser("endings"); s.add_argument("--id")
    s = sp.add_parser("list"); s.add_argument("--genre"); s.add_argument("--mood"); s.add_argument("--ok-only", action="store_true")
    a = ap.parse_args()
    {"add-commons": cmd_add_commons, "add-archive": cmd_add_archive, "add-oga": cmd_add_oga, "analyze": cmd_analyze, "endings": cmd_endings, "list": cmd_list}.get(a.cmd, lambda a: ap.print_help())(a)
