"""sublib - shared code of eb-subber (subs_build / subs_render / subs_patch / subs_preview).

Model (CONTRACTS subs/1 + extra fields):
  cue = {"id":"Q001", "w":[spoken word ids, in order, incl. words dropped from the text],
         "said":"what she said (ASR text, word fixes applied)", "text":"corrected subtitle text",
         "lines":["line 1","line 2"], "emph":[anchor word ids of emphasised tokens],
         "tok":[{"t":"cost","a":"W00198","e":0}],          # display token -> anchor spoken word (highlight time)
         "phrase":"P041", "corrected":true|false}
  Timing is NEVER stored: it is derived at render time from ebio.Project.timeline() + onsets (raw time).

Rules implemented here (sources):
  max 2 lines x 42 chars, reading speed 17 cps wanted / 21 hard, min 0.8 s, max 6 s, 2-frame gap, a cue never
  hangs over a cut: old engine caption_qa.py (~/Apps/oftv-edit-engine/engine/caption_qa.py) + Netflix English TTSG.
  never split a name / article+noun / number+unit, no single orphan word: DUCK notes (Tel / Aviv torn), c_split.
  pause 0.55 s ends a run: old engine subtitler.py PAUSE.
"""
import difflib, hashlib, json, math, os, re, subprocess, sys

sys.path.insert(0, "/Volumes/CLAUDE/1_Brain/knowledge/oftv/editor-brain/tools")
import ebio  # noqa: E402

EDITOR = ebio.HOME
SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRATCH = "/Volumes/CLAUDE/3_Work/scratch/eb-subber"
SUBS = "30_elements/subs"

MAX_LINE, MAX_LINES = 42, 2
CPS, CPS_HARD = 17.0, 21.0
MIN_DUR, MAX_DUR = 0.8, 6.0
LINGER = 0.3            # cue stays after its last word
HL_TAIL = 0.15          # last word stays highlighted after its end
MIN_HL = 0.067          # 4 frames at 60 fps: shortest highlight that is seen (two onsets closer than this are pushed apart)
GAP_CLOSE = 0.2         # a gap to the next cue shorter than this is closed
PAUSE_RUN = 0.55

STRIP = "¡!¿?.,;:…\"'«»()“”—–"
DET = set("a an the my your his her our their its this that these those some any every each no another".split())
AFTER_BAD = DET | set("""to of in on at for with from by and but or nor is are was were be been am i i'm i'll i've you're it's
we we're they they're he she it not very as if than because when who which what where why how don't doesn't didn't can't
won't isn't aren't will would can could should must may might has have had do does did so into about over under after
before mr mrs ms dr st""".split())
UNITS = set("""shekel shekels nis ₪ dollar dollars usd $ euro euros eur € pound pounds £ km kilometres kilometers kilometer
mile miles meter meters metres m kg kilos gram grams minutes minute min hours hour h seconds second years year days day
percent % degrees degree °""".split())
# a cue/line gladly starts with these (old engine subtitler.py BEFORE_GOOD)
BEFORE_GOOD = set("""and but or because so that which who when where while if then with for in on at from like than as
before after until about into to by without through during since though although unless i you we they he she it""".split())
NUM_WORDS = set("""one two three four five six seven eight nine ten eleven twelve fifteen twenty thirty forty fifty sixty
seventy eighty ninety hundred thousand million""".split())
NUM_RE = re.compile(r"^[#$€£₪]?\d[\d.,:/x×\-–]*[%°a-z]{0,3}$", re.I)
SENT_END = re.compile(r"[.!?…]+[\"'»)”]*$")
EMPH_FLAGS_DEFAULT = ["place", "name", "brand", "price", "number"]


def core(t):
    return str(t).strip(STRIP)


def norm(t):
    return core(t).lower().replace("’", "'")


def is_number(t):
    c = norm(t)
    return bool(NUM_RE.match(c)) or c in NUM_WORDS


def names_dict():
    """Shared names dictionary (owned by eb-sub-critics, read here so maker and critic spell the same way)."""
    p = os.path.expanduser("~/.claude/skills/eb-sub-critics/names.json")
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return {"names": {}}


def multiword_names():
    out = set()
    for k in names_dict().get("names", {}):
        if " " in k: out.add(k.lower())
    return out | {"tel aviv", "only fans", "new york", "dead sea", "red sea", "thank you", "of course", "a lot", "right now"}


# --------------------------------------------------------------------------------------------------------- project
class Ctx:
    def __init__(self, root):
        self.P = ebio.Project(root)
        self.edl = self.P.load("20_plan/edl.json")
        self.fps = float(self.edl.get("fps") or 30)
        self.size = tuple(self.edl.get("size") or (1920, 1080))
        self.W = self.P.words()
        self.wj = self.P.load("10_analysis/words.json")
        self.tl = self.P.timeline(write=False)      # never written by this skill (assembler owns timeline.json)
        self.sources = {f["id"]: f for f in self.P.load("10_analysis/sources.json")["files"]}

    def rel(self, *a):
        return os.path.join(SUBS, *a)

    def load(self, name, default=None):
        return self.P.load(self.rel(name), default)

    def save(self, name, data, schema):
        return self.P.save(self.rel(name), data, schema=schema, made_by="eb-subber")

    def a_clips(self):
        return [c for c in self.tl["clips"] if c.get("track", "A") == "A"]

    def used_words(self):
        """[(clip_row, [word ids in timeline order])] for every A clip."""
        out, byf = [], {}
        edl_by = {c["id"]: c for c in self.edl["clips"]}
        for row in self.a_clips():
            c = edl_by[row["id"]]
            ids = [w for w in self.tl["words"] if self.W[w]["f"] == row["f"]
                   and row["tl_s"] - 1e-3 <= self.tl["words"][w][0] < row["tl_e"] - 1e-3   # a word starting at the clip end belongs to the next clip (2026-11-22, Sakura C043/C044 doubled "Here")
                   and (not c.get("w_in") or c["w_in"] <= w <= c["w_out"])]
            ids.sort(key=lambda w: self.tl["words"][w][0])
            out.append((row, ids))
        return out

    def raw_path(self, f):
        return self.P.path(self.sources[f]["path"])


# --------------------------------------------------------------------------------------------------------- onsets
def refined_starts(cx, wids):
    """raw-time start per word: cutter's refined times if present, else our energy onsets (cached onsets.json)."""
    out = {}
    cut = cx.P.load("20_plan/word_times.json", default={}) if cx.P.exists("20_plan/word_times.json") else {}
    for w in wids:
        ww = cx.W[w]
        if "s_ref" in ww: out[w] = (ww["s_ref"], "words.s_ref")
        elif (cut.get("words", {}).get(w) or {}).get("s") is not None: out[w] = (cut["words"][w]["s"], "cutter word_times")   # e2e: end-only entries have s=null
    missing = [w for w in wids if w not in out]
    if missing:
        on = cx.load("onsets.json", default={"words": {}})
        if on.get("v") != ONSET_V: on = {"words": {}, "v": ONSET_V}
        need = [w for w in missing if w not in on["words"] or abs(on["words"][w]["s_whisper"] - cx.W[w]["s"]) > 1e-4]
        if need:
            on["words"].update(energy_onsets(cx, need))
            on["method"] = ("energy onset on RAW audio: 150-4000 Hz band, RMS 20 ms / hop 5 ms, see sublib.energy_onsets "
                            "(a: start in silence -> rise; b: pause inside the word span -> rise after it; c: rise <= 150 ms "
                            "before a start that sits in sound -> earlier; d: span glued to the previous word holds more voiced segments "
                            "than syllables -> start of the last n_syll segments; e: an unvoiced weak breath + silence before the word "
                            "-> the word after it)")
            cx.save("onsets.json", on, "subs_onsets/1")
        for w in missing: out[w] = (on["words"][w]["s"], "energy")
    return out


def _audio(path, t0, dur, sr=16000):
    import numpy as np
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-threads", "4", "-ss", "%.3f" % max(0, t0), "-t", "%.3f" % dur, "-i", path,
           "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"]
    b = subprocess.run(cmd, capture_output=True, check=True).stdout
    return np.frombuffer(b, dtype=np.float32)


def envelope_db(x, sr=16000, win=0.02, hop=0.005, band=(150, 4000)):
    import numpy as np
    from scipy.signal import butter, sosfiltfilt
    if len(x) < 64: return np.zeros(1)
    sos = butter(4, list(band), btype="band", fs=sr, output="sos")
    y = sosfiltfilt(sos, x)
    w, h = int(win * sr), int(hop * sr)
    n = max(1, (len(y) - w) // h + 1)
    e = np.array([np.sqrt(np.mean(y[i * h:i * h + w] ** 2) + 1e-12) for i in range(n)])
    return 20 * np.log10(e + 1e-9)


ONSET_V = 7


def syllables(t):
    """rough English syllable count (vowel groups, silent final e): else 1, something 2, watching 2, video 3.
    An acronym said letter by letter (OFTV, USA) = one syllable per letter (W = 3)."""
    raw = re.sub(r"[^A-Za-z]", "", str(t))
    if len(raw) >= 2 and raw.isupper(): return sum(3 if ch == "W" else 1 for ch in raw)
    w = raw.lower()
    if not w: return 1
    n = len(re.findall(r"[aeiouy]+", w))
    if w.endswith("e") and not w.endswith(("le", "ee", "ye")) and n > 1: n -= 1
    return max(1, n)


def energy_onsets(cx, wids):
    """Three cases (Sakura test slice, checked on spectrograms 2026-11-22):
    a) start in silence (Whisper early)          -> first rise >= thr after it (backtracked to the soft level)
    b) start in the DECAYING tail of the previous word (level over the 60 ms before s > 60 ms after s + 3 dB) or in sound
       that began >= 150 ms before s (previous word running on), then within 250 ms a pause of >= 120 ms inside the word span, then the word
       (Whisper stretched the word over the pause: 'streets' -370 ms)  -> rise after that pause
    c) start already inside the word's sound but a rise from silence lies <= 200 ms earlier, after the previous
       word's end (Whisper late: 'you' +110, 'cafe' +95)                -> that rise
    thr = floor + 35% (peak - floor), soft = floor + 15%, floor = p10 over +-1 s, peak = max over the word span."""
    import numpy as np
    HOP = 0.005
    res, byf = {}, {}
    for w in wids: byf.setdefault(cx.W[w]["f"], []).append(w)
    order = {}
    for f in byf:
        allf = sorted((x for x in cx.W.values() if x["f"] == f), key=lambda x: x["s"])
        for k, x in enumerate(allf): order[x["id"]] = (allf[k - 1]["e"] if k else None)
    for f, ws in byf.items():
        t0 = max(0.0, min(cx.W[w]["s"] for w in ws) - 1.2); t1 = max(cx.W[w]["e"] for w in ws) + 1.0
        x = _audio(cx.raw_path(f), t0, t1 - t0)
        env = envelope_db(x)
        e_lo, e_hi = envelope_db(x, band=(150, 900)), envelope_db(x, band=(2000, 7000))   # voiced vs unvoiced (breath test)
        idx = lambda t: int(round((t - t0) / HOP))
        for w in ws:
            s, e = cx.W[w]["s"], cx.W[w]["e"]
            lo, hi = max(0, idx(s - 1.0)), min(len(env), idx(e + 0.5))
            a, b = max(0, idx(s)), min(len(env), max(idx(e), idx(s) + 2))
            rec = {"s_whisper": s, "s": s, "shift": 0.0, "how": "kept"}
            if hi - lo > 10 and b - a > 2:
                floor = float(np.percentile(env[lo:hi], 10)); peak = float(env[a:b].max())
                if peak - floor > 6:
                    thr = floor + 0.35 * (peak - floor); soft = floor + 0.15 * (peak - floor); quiet = floor + 0.2 * (peak - floor)

                    def rise_after(k0, k1):
                        k = next((i for i in range(k0, k1) if env[i] >= thr), None)
                        if k is None: return None
                        j = k
                        while j > k0 and k - j < int(0.04 / HOP) and env[j - 1] > soft: j -= 1
                        return j
                    ns, how = None, "kept"
                    if env[a] < thr:                                                    # a)
                        j = rise_after(a, min(b, a + int(0.45 / HOP)))
                        if j is not None: ns, how = t0 + j * HOP, "rise"
                    tail = a >= int(0.06 / HOP) and env[a - int(0.06 / HOP):a].mean() > env[a:a + int(0.06 / HOP)].mean() + 3   # sound at s is decaying
                    # or: the sound at s started >= 0.15 s before s (it is the previous word running on)
                    kk = a
                    while kk > 0 and env[kk - 1] >= soft: kk -= 1
                    prev_word = (a - kk) * HOP >= 0.15
                    if ns is None and (tail or prev_word):                              # b)
                        lim = a + int(0.25 / HOP); run = 0; gap_end = None   # the gap must start soon after the stated start
                        for i in range(a, b):
                            if env[i] < quiet: run += 1
                            else:
                                if run * HOP >= 0.12 and i - run <= lim: gap_end = i
                                run = 0
                        if gap_end is not None:
                            j = rise_after(gap_end, b)
                            if j is not None: ns, how = t0 + j * HOP, "after_pause"
                    if ns is None:                                                      # c)
                        pe = order.get(w)
                        k0 = max(idx(s - 0.2), idx(pe - 0.2) if pe is not None else 0, 0)
                        sil = [i for i in range(k0, a) if env[i] < soft]
                        if sil:
                            j = rise_after(sil[-1], a + 1)
                            if j is not None and j < a - 1: ns, how = t0 + j * HOP, "earlier"
                    if ns is not None and abs(ns - s) <= 0.01: ns, how = None, "kept"   # a 'shift' under 10 ms is no shift: let d) look
                    if ns is None:                                                      # d)
                        # e2e 2026-11-22 'else' (Q009): Whisper glued the tail of the previous word to this one
                        # ('some|thing' 13.06-13.34 + 13.43-13.64, 'else' really 13.80). The stated span holds MORE voiced
                        # segments (runs >= thr split by >= 90 ms below thr) than the word has syllables, and the
                        # previous word ends exactly where this one starts -> the word = its LAST n_syll segments.
                        pe = order.get(w)
                        if pe is not None and s - pe <= 0.05 and e - s >= 0.45:
                            segs_, i, run, cur = [], a, 0, None
                            for i in range(a, b):
                                if env[i] >= thr:
                                    if cur is None or run * HOP >= 0.09: cur = [i, i]; segs_.append(cur)
                                    cur[1] = i; run = 0
                                else: run += 1          # below the speech threshold (the 'quiet' level is too low on a noisy floor)
                            ns_y = syllables(cx.W[w]["t"])
                            if len(segs_) > ns_y:
                                k = segs_[len(segs_) - ns_y][0]
                                kk = k
                                while kk > 0 and k - kk < int(0.04 / HOP) and env[kk - 1] > soft: kk -= 1
                                ns, how = t0 + kk * HOP, "glued_tail"
                    # e) BREATH skip (e2e 2026-11-22 'For' F84 7.16-7.44: 280 ms of unvoiced noise ~30 dB under the voice,
                    #    60 ms silence, then the voiced word at 7.54). If the onset found so far opens an UNVOICED (high band
                    #    >= low band), WEAK (>= 12 dB under what follows) segment that ends in >= 50 ms of silence, the word
                    #    starts at the next rise (only if that rise is inside the word span).
                    k = idx(ns if ns is not None else s)
                    if 0 <= k < len(env) - 2 and env[k] >= soft - 6:
                        kend = k
                        while kend < len(env) and env[kend] >= soft and (kend - k) * HOP < 0.6: kend += 1
                        if (kend - k) * HOP < 0.6 and kend > k:
                            unv = float(np.median(e_hi[k:kend] - e_lo[k:kend])) >= 0
                            j2 = kend
                            while j2 < min(len(env), kend + int(0.5 / HOP)) and env[j2] < soft: j2 += 1
                            if unv and (j2 - kend) * HOP >= 0.05 and j2 < min(len(env), b):
                                seg_pk = float(env[k:kend].max()); nxt_pk = float(env[j2:min(len(env), j2 + int(0.25 / HOP))].max())
                                if nxt_pk - seg_pk >= 12: ns, how = t0 + j2 * HOP, "after_breath"
                    if ns is not None and abs(ns - s) > 0.01 and ns < e - 0.03:
                        rec = {"s_whisper": s, "s": round(ns, 3), "shift": round(ns - s, 3), "how": how}
                    rec["floor_db"] = round(floor, 1); rec["peak_db"] = round(peak, 1)
            res[w] = rec
    return res


# --------------------------------------------------------------------------------------------------------- text
def display_word(cx, w, word_fixes, raw=False):
    """raw=True -> what the ASR heard (for `said`); else subber fix > analyst fix > ASR."""
    ww = cx.W[w]
    t = ww["t"] if raw else ((word_fixes.get(w) or {}).get("t") or ww.get("fix") or ww["t"])
    return t + (ww.get("punct") or "")


def align_tokens(spoken, corrected):
    """spoken: [(wid, text)], corrected: [text tokens]. Returns [{'t','a'}] with anchors (monotonic):
    equal -> 1:1, replace -> proportional, insert -> previous spoken word (next one if at the start),
    delete -> that spoken word has no token (its time extends the previous highlight)."""
    A = [norm(t) for _, t in spoken]; B = [norm(t) for t in corrected]
    sm = difflib.SequenceMatcher(None, A, B, autojunk=False)
    out = []
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            for k in range(j2 - j1): out.append({"t": corrected[j1 + k], "a": spoken[i1 + k][0]})
        elif op == "replace":
            # e2e 2026-11-22: inside a replace block first match tokens to spoken words that look alike ("called"="called",
            # "knafeh"~"knafe"), monotonic; only the rest is proportional. Pure proportional anchored "knafeh" to "called"
            # and "called" to "that's" (c_hl: -217 ms).
            last = i1 - 1
            for j in range(j1, j2):
                hit = next((i for i in range(last + 1, i2) if difflib.SequenceMatcher(None, A[i], B[j]).ratio() >= 0.75), None)
                if hit is None:
                    hit = max(last if last >= i1 else i1, i1 + int((j - j1) * (i2 - i1) / (j2 - j1)))
                last = hit
                out.append({"t": corrected[j], "a": spoken[min(hit, i2 - 1)][0]})
        elif op == "insert":
            i = i1 - 1 if i1 > 0 else 0
            for j in range(j1, j2): out.append({"t": corrected[j], "a": spoken[min(i, len(spoken) - 1)][0], "_free": True})
        if op == "replace":
            for t in out[-(j2 - j1):]: t["_free"] = True
        if op == "equal":
            for t in out[-(j2 - j1):]: t["_eq"] = True
    # moved words ("national Israel money" -> "Israel's national money"): a free token whose stem matches a spoken word
    # that no equal token uses takes THAT word's time - it is never highlighted before she says it (order may jump)
    used = {t["a"] for t in out if t.get("_eq")}
    stem = lambda x: re.sub(r"('s|s)$", "", norm(x))
    for t in out:
        if t.pop("_free", False):
            for w, txt in spoken:
                if w not in used and len(stem(txt)) >= 3 and stem(txt) == stem(t["t"]):
                    t["a"] = w; used.add(w); break
        t.pop("_eq", None)
    return out


def protected(a, b, names2, flags_a=(), flags_b=()):
    """True if a line/cue break between tokens a|b is forbidden."""
    na, nb = norm(a), norm(b)
    if SENT_END.search(a) or a.rstrip().endswith((",", ";", ":")): return False
    if (na + " " + nb) in names2: return True
    if na in DET: return True                                         # article / determiner + noun
    if is_number(a) and (nb in UNITS or nb.rstrip("s") in UNITS): return True   # number + unit
    if na in UNITS and na in ("$", "€", "£", "₪"): return True
    named = {"name", "place", "brand"}
    if named & set(flags_a) and named & set(flags_b) and core(a)[:1].isupper() and core(b)[:1].isupper(): return True
    return False


def break_cost(a, b, names2, fa=(), fb=()):
    if protected(a, b, names2, fa, fb): return math.inf
    c = 0.0
    if norm(a) in AFTER_BAD: c += 30
    if SENT_END.search(a): c -= 20
    elif a.rstrip().endswith((",", ";", ":", "—")): c -= 8
    elif norm(b) in BEFORE_GOOD: c -= 4
    else: c += 20                                                     # inside a phrase ("street | cafe"); outweighs a pause bonus
    return c


def split_lines(toks, names2, flags=None):
    """toks: list of str. Returns list of lines (1 or 2) or None if impossible."""
    flags = flags or [()] * len(toks)
    s = " ".join(toks)
    if len(s) <= MAX_LINE: return [s]
    best = None
    for k in range(1, len(toks)):
        l1, l2 = " ".join(toks[:k]), " ".join(toks[k:])
        if len(l1) > MAX_LINE or len(l2) > MAX_LINE: continue
        bc = break_cost(toks[k - 1], toks[k], names2, flags[k - 1], flags[k])
        if bc == math.inf: continue
        orphan = 40 if (k == 1 or k == len(toks) - 1) else 0
        cost = bc + abs(len(l1) - len(l2)) * 1.0 + orphan + (3 if len(l1) > len(l2) else 0)
        if best is None or cost < best[0]: best = (cost, [l1, l2])
    return best[1] if best else None


# --------------------------------------------------------------------------------------------------------- timing
def word_times(cx, wids):
    """timeline (onset, end) per word id, onset refined."""
    rs = refined_starts(cx, wids)
    out = {}
    for w in wids:
        s, e = cx.tl["words"][w]
        shift = rs[w][0] - cx.W[w]["s"]
        out[w] = (round(min(s + shift, e - 0.02), 3), e)
    return out


def cue_timing(cx, cues, allow_test=False):
    """Derived timing per cue: {"id", "s", "e", "groups":[{"toks":[idx..], "s", "e"}]} in timeline seconds."""
    allw = [w for q in cues for w in q["w"]]
    T = word_times(cx, allw)
    cuts = [c["tl_e"] for c in cx.a_clips()]
    two = 2.0 / cx.fps
    rows = []
    for q in cues:
        shift = float(q.get("test_shift_s") or 0.0)
        if shift and not (allow_test or os.environ.get("EB_SUBS_TEST") == "1"):
            raise SystemExit("cue %s has test_shift_s (planted defect) - refuse to render without EB_SUBS_TEST=1" % q["id"])
        anchors = [t["a"] for t in q["tok"]]
        s = min(T[a_][0] for a_ in anchors)
        spoken_end = max(T[w][1] for w in q["w"])
        groups, byA = [], {}
        for i, t in enumerate(q["tok"]):                 # one group per spoken anchor word (tokens may share one)
            if t["a"] in byA: byA[t["a"]]["toks"].append(i)
            else: byA[t["a"]] = {"a": t["a"], "toks": [i]}; groups.append(byA[t["a"]])
        groups.sort(key=lambda g: T[g["a"]][0])          # highlight follows the VOICE order
        rows.append({"id": q["id"], "s": s, "spoken_end": spoken_end, "groups": groups, "shift": shift,
                     "chars": len(q["text"]), "w_last": q["w"][-1], "end_on_cut": bool(q.get("end_on_cut"))})
    for i, r in enumerate(rows):
        nxt = rows[i + 1]["s"] if i + 1 < len(rows) else cx.tl["dur"]
        e = max(r["spoken_end"] + LINGER, r["s"] + MIN_DUR)
        e = min(e, r["s"] + MAX_DUR)
        # never hang over a picture cut once its words are over (if min duration is still met)
        cut = next((c for c in cuts if r["spoken_end"] - 0.02 <= c < e), None)
        if cut is not None and (cut - r["s"] >= MIN_DUR or r.get("end_on_cut")): e = cut   # end_on_cut: per-cue override (2026-11-23, Sakura Q018: 0.1 s bleed past the cut)
        if nxt - e < GAP_CLOSE and not (r.get("end_on_cut") and cut is not None): e = nxt
        e = min(e, nxt)
        r["e"] = e
        prev = None
        for g in r["groups"]:                     # monotonic: every spoken word keeps >= MIN_HL on screen highlighted
            g["s"] = max(r["s"], T[g["a"]][0], (prev + MIN_HL) if prev is not None else -1)
            prev = g["s"]
        for gi, g in enumerate(r["groups"]):
            if gi + 1 < len(r["groups"]): g["e"] = r["groups"][gi + 1]["s"]
            else: g["e"] = max(g["s"] + MIN_HL, min(e, T[g["a"]][1] + HL_TAIL))
        if r["shift"]:
            r["s"] += r["shift"]; r["e"] += r["shift"]
            for g in r["groups"]: g["s"] += r["shift"]; g["e"] += r["shift"]
    return rows


# --------------------------------------------------------------------------------------------------------- style
def hexrgb(h, a=255):
    h = h.lstrip("#"); return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), a)


def font_path(rel):
    return rel if os.path.isabs(rel) else os.path.join(EDITOR, rel)


def sha(obj):
    return hashlib.sha1(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]
