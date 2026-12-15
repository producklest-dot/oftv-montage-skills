"""Safe editing of the editor brain source (build_brain.py) for eb-librarian.

Every change: validate ids -> backup build_brain.py -> insert one block before the `# ---------- DUCK's laws` marker
-> bump the patch digit of the version -> rebuild (python3 build_brain.py, which also regenerates cards/) ->
verify (no dangling links, new ids present, `eb` finds them) -> on any failure restore the backup and rebuild.
--dry-run does the whole thing in a throw-away sandbox copy and never touches the target folder or memory."""
import datetime, hashlib, json, os, re, shutil, subprocess, sys

LIVE = os.path.realpath(os.path.expanduser("~/Editor"))
MEMORY = "/Users/lest/.claude/projects/-Volumes-DUCK-SSD-U-Claude-Brain/memory/editor-brain-project.md"
SCRATCH = "/Volumes/CLAUDE/3_Work/scratch/eb-librarian"
MARKER = "# ---------- DUCK's laws"
VERSION_RE = re.compile(r'(data = \{"version": ")([0-9.]+)(")')


def stamp(): return datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
def sha(text): return hashlib.sha1(text.encode("utf-8")).hexdigest()


class Brain:
    def __init__(self, d):
        self.dir = d
        D = json.load(open(os.path.join(d, "brain.json"), encoding="utf-8"))
        self.version, self.N, self.L = D["version"], {n["id"]: n for n in D["nodes"]}, D["links"]

    def group(self, i): return self.N[i]["g"] if i in self.N else None


def ids_in_source(src, prefix_re):
    return set(re.findall(prefix_re, src))


def next_rule_id(B, src):
    """max over brain.json AND the source text (blocks not built yet), +1."""
    nums = [int(i[1:]) for i in B.N if re.fullmatch(r"r\d+", i)]
    nums += [int(x) for x in re.findall(r'"r(\d+)"', src)]
    return "r%d" % (max(nums) + 1)


def next_check_id(B, src, critic):
    base = "k_%s_y" % critic[2:]
    nums = [int(i[len(base):]) for i in B.N if i.startswith(base) and i[len(base):].isdigit()]
    nums += [int(x) for x in re.findall(r'"%s(\d+)"' % re.escape(base), src)]
    return "%s%d" % (base, (max(nums) + 1) if nums else 0)


def next_note_id(B, src):
    nums = [int(i[2:]) for i in B.N if re.fullmatch(r"n_\d+", i)] + [int(x) for x in re.findall(r'"n_(\d+)"', src)]
    return "n_%d" % ((max(nums) + 1) if nums else 0)


def bump(v):
    p = v.split(".")
    if len(p) >= 3: p[-1] = str(int(p[-1]) + 1)
    else: p.append("1")
    return ".".join(p)


def q(s): return json.dumps(s, ensure_ascii=False)


def insert_block(src, block):
    if src.count(MARKER) != 1: raise SystemExit("marker %r found %d times in build_brain.py - refusing" % (MARKER, src.count(MARKER)))
    i = src.index(MARKER)
    return src[:i] + block.rstrip() + "\n\n" + src[i:]


def bump_source(src):
    m = VERSION_RE.search(src)
    if not m: raise SystemExit('version line `data = {"version": "..."` not found')
    new = bump(m.group(2))
    return VERSION_RE.sub(lambda x: x.group(1) + new + x.group(3), src, count=1), m.group(2), new


def sandbox(target):
    """Throw-away copy of the brain folder for --dry-run (references/ is linked read-only: build only reads it)."""
    d = os.path.join(SCRATCH, "dryrun-" + stamp()); os.makedirs(d)
    for f in ["build_brain.py", "eb", "brain3d.template.html", "brain.json"]:
        if os.path.exists(os.path.join(target, f)): shutil.copy2(os.path.join(target, f), d)
    if os.path.isdir(os.path.join(target, "references")): os.symlink(os.path.join(target, "references"), os.path.join(d, "references"))
    if os.path.isdir(os.path.join(target, "tools")): os.symlink(os.path.join(target, "tools"), os.path.join(d, "tools"))
    return d


def build(d):
    r = subprocess.run([sys.executable, "build_brain.py"], cwd=d, capture_output=True, text=True, timeout=300)
    return r.returncode == 0, (r.stdout + r.stderr).strip()


def eb(d, *args):
    r = subprocess.run([sys.executable, os.path.join(d, "eb")] + list(args), capture_output=True, text=True, timeout=60)
    return r.stdout + r.stderr


def verify(d, new_ids, eb_probe):
    """-> list of problems (empty = ok)."""
    probs = []
    B = Brain(d); ids = set(B.N)
    dang = [l for l in B.L if l["source"] not in ids or l["target"] not in ids]
    if dang: probs.append("dangling links: %s" % dang[:3])
    for i in new_ids:
        if i not in ids: probs.append("new id %s missing from brain.json" % i)
    for args, must in eb_probe:
        out = eb(d, *args)
        if must not in out: probs.append("`eb %s` does not show %s" % (" ".join(args), must))
    return probs, B.version


def apply(target, block, new_ids, eb_probe, dry_run, memory_line, memory_file=MEMORY):
    target = os.path.realpath(target)
    work = sandbox(target) if dry_run else target
    bp = os.path.join(work, "build_brain.py")
    src0 = open(bp, encoding="utf-8").read(); h0 = sha(src0)
    if "_n0 = max(" in src0 and any(re.fullmatch(r"r\d+", i) for i in new_ids):
        print("WARNING: build_brain.py auto-numbers reference-synthesis rules (_n0 = max(...)) BEFORE this block; if "
              "references/synthesis/rules.json grows, its new rules will take %s and the build will fail on duplicate ids. "
              "Fix belongs to the synthesis block (stable ids)." % ", ".join(i for i in new_ids if re.fullmatch(r"r\d+", i)))
    src1, v_old, v_new = bump_source(insert_block(src0, block))
    backup = None
    if not dry_run:
        backup = bp + ".bak-" + stamp(); shutil.copy2(bp, backup)
        if sha(open(bp, encoding="utf-8").read()) != h0: raise SystemExit("build_brain.py changed while we worked - retry")
    open(bp, "w", encoding="utf-8").write(src1)
    ok, log = build(work)
    probs = [] if ok else ["build failed: " + log[-600:]]
    if ok: probs, v_built = verify(work, new_ids, eb_probe)
    if probs and not dry_run:
        shutil.copy2(backup, bp); build(work)
        raise SystemExit("FAILED, restored %s from %s and rebuilt:\n  %s" % (bp, backup, "\n  ".join(probs)))
    print("%s %s  version %s -> %s  (%s)" % ("DRY-RUN" if dry_run else "APPLIED", ", ".join(new_ids), v_old, v_new, work))
    print("build:", log.splitlines()[0] if log else "-")
    if probs: print("PROBLEMS:\n  " + "\n  ".join(probs)); return False
    print("verified: no dangling links; " + "; ".join("eb %s -> %s found" % (" ".join(a), m) for a, m in eb_probe))
    line = "- %s librarian v%s: %s" % (datetime.date.today().isoformat(), v_new, memory_line)
    if dry_run:
        print("memory line (NOT written in dry-run):", line); print("inserted block:\n" + block)
    else:
        open(memory_file, "a", encoding="utf-8").write(("\n" if not open(memory_file, encoding="utf-8").read().endswith("\n") else "") + line + "\n")
        print("backup:", backup); print("memory +1 line ->", memory_file)
    return True
