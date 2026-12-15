"""video-critic: objective checks + review material for a finished edit.

usage: python critic.py VIDEO [--ass subs.ass] [--voice voice.wav] [--music music.wav] [--out DIR]
Writes DIR/report.json, DIR/report.md, DIR/cuts_sheet_*.jpg, DIR/timeline_sheet.jpg.
"""
import argparse, json, re, subprocess, sys, os
from pathlib import Path
import numpy as np

AUDIO_PY = next((c for c in ("/Users/lest/Projects/MONTAGE/env/audio/bin/python", "/Users/lest/venvs/audio/bin/python") if __import__("os").path.exists(c)), "/Users/lest/venvs/audio/bin/python")  # CLAUDE_ENV first (2026-11-29: old disk corrupt)      # has speechmos, librosa, pyloudnorm
OFTV_CHECK = r"/Users/lest/oftv-checker/oftv-check.py"

def sh(cmd, **kw):
    return subprocess.run([str(c) for c in cmd], capture_output=True, text=True, encoding="utf-8", errors="replace", **kw)

def duration(p):
    return float(sh(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", p]).stdout)

def luma_series(video, fps=10):
    """mean luma per frame at `fps`, plus scene scores (scdet)."""
    r = sh(["ffmpeg", "-hide_banner", "-nostats", "-i", video, "-vf", f"fps={fps},scale=160:-2,format=gray,signalstats,metadata=print:key=lavfi.signalstats.YAVG", "-an", "-f", "null", "-"])
    ys = [float(x) for x in re.findall(r"lavfi\.signalstats\.YAVG=([0-9.]+)", r.stderr)]
    r2 = sh(["ffmpeg", "-hide_banner", "-nostats", "-i", video, "-vf", "scale=480:-2,scdet=threshold=12", "-an", "-f", "null", "-"])
    cuts = [(float(t), float(s)) for s, t in re.findall(r"lavfi\.scd\.score: ([0-9.]+), lavfi\.scd\.time: ([0-9.]+)", r2.stderr)]
    return np.array(ys), cuts

def flicker(ys, fps=10):
    """brightness pumping: >=2 direction changes of >=12 luma within 1.2 s."""
    d = np.diff(ys); big = np.where(np.abs(d) >= 12)[0]
    out = []
    for i in big:
        win = big[(big >= i) & (big <= i + int(1.2 * fps))]
        if len(win) >= 3 and (np.diff(np.sign(d[win])) != 0).sum() >= 2:
            t = float(i / fps)
            if not out or t - out[-1] > 1.5: out.append(round(t, 2))
    return out

def transition_density(cuts, ys, fps=10, win=1.5):
    """clusters of several visual events (hard cuts or big luma swings) inside `win` seconds."""
    ev = sorted([t for t, _ in cuts] + [i / fps for i in np.where(np.abs(np.diff(ys)) >= 18)[0]])
    out = []
    for i, t in enumerate(ev):
        cl = [x for x in ev if t <= x <= t + win]
        if len(cl) >= 3 and (not out or t - out[-1] > win): out.append(round(float(t), 2))
    return out

def audio_checks(video, tmp, voice=None):
    wav = tmp / "_a.wav"
    sh(["ffmpeg", "-y", "-v", "error", "-i", voice or video, "-vn", "-ac", "2", "-ar", "48000", wav])
    import wave
    with wave.open(str(wav)) as w:
        x = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32).reshape(-1, 2) / 32768
    m = x.mean(1); sr = 48000
    # clicks / hard audio edges: sample jumps far above local level
    d = np.abs(np.diff(m))
    c = np.concatenate([[0], np.cumsum(m.astype(np.float64) ** 2)]); K = 19200; n = len(m)
    lo = np.clip(np.arange(n) - K // 2, 0, n); hi = np.clip(np.arange(n) + K // 2, 0, n)
    rms = (np.sqrt((c[hi] - c[lo]) / np.maximum(hi - lo, 1)) + 1e-4)[1:]          # 0.4 s local RMS
    idx = np.where((d > 0.05) & (d > 12 * rms))[0]                                  # true discontinuities, not plosives
    clicks = []
    for i in idx:
        t = i / sr
        if not clicks or t - clicks[-1] > 0.5: clicks.append(round(float(t), 2))
    # gap floor (noise between phrases) on 50 ms windows
    w = int(0.05 * sr); k = len(m) // w
    db = 20 * np.log10(np.sqrt((m[:k * w].reshape(k, w) ** 2).mean(1)) + 1e-9)
    return {"clicks": clicks[:30], "floor_p10_db": round(float(np.percentile(db, 10)), 1), "rms_p50_db": round(float(np.percentile(db, 50)), 1)}, wav

def dnsmos(wav, tmp):
    if not Path(AUDIO_PY).exists(): return None
    code = (
        "import sys,numpy as np,soundfile as sf,librosa\nfrom speechmos import dnsmos\n"
        "x,sr=sf.read(sys.argv[1],dtype='float32');x=x.mean(1) if x.ndim>1 else x\n"
        "x=librosa.resample(x,orig_sr=sr,target_sr=16000);x=x/(abs(x).max()+1e-9)*0.9;o=[]\n"
        "for s in range(0,len(x)-16000*9,16000*9):\n c=x[s:s+16000*9]\n if (abs(c)>0.02).mean()<0.25: continue\n r=dnsmos.run(c,16000);o.append([r['sig_mos'],r['bak_mos'],r['ovrl_mos']])\n"
        "print(*np.round(np.mean(o,0),2))\n")
    f = tmp / "_dn.py"; f.write_text(code)
    r = sh([AUDIO_PY, f, wav])
    try: s, b, o = map(float, r.stdout.split()); return {"sig": s, "bak": b, "ovrl": o}
    except Exception: return {"error": r.stderr[-300:]}

def stems_checks(voice, music):
    if not (voice and music): return None
    code = (
        "import sys,numpy as np,soundfile as sf,pyloudnorm as pyln\n"
        "v,sr=sf.read(sys.argv[1]);m,_=sf.read(sys.argv[2]);v=np.stack([v,v],1) if v.ndim==1 else v;n=min(len(v),len(m))\n"
        "M=pyln.Meter(sr,block_size=3.0);d=[];ml=[]\n"
        "for s in range(8*sr,n-3*sr,3*sr):\n w=v[s:s+3*sr]\n if (np.abs(w).max(1)>0.01).mean()<0.4: continue  # pause (she is silent): balance is judged only where she speaks\n a=M.integrated_loudness(w);b=M.integrated_loudness(m[s:s+3*sr]);d.append(a-b);ml.append(b)\n"
        "print(round(float(np.median(d)),1),round(float(np.min(d)),1),round(float(np.percentile(ml,90)-np.percentile(ml,10)),1))\n")
    tmp = Path(os.environ.get("TEMP") or os.environ.get("TMPDIR") or __import__("tempfile").gettempdir()) / "_stems.py"; tmp.write_text(code)
    r = sh([AUDIO_PY, tmp, voice, music])
    try: a, b, c = map(float, r.stdout.split()); return {"voice_over_music_median_db": a, "voice_over_music_min_db": b, "music_spread_db": c}
    except Exception: return {"error": r.stderr[-300:]}

def subs_checks(ass):
    if not ass: return None
    txt = Path(ass).read_text(encoding="utf-8")
    styles = set(re.findall(r"^Dialogue: [^,]*,[^,]*,[^,]*,([^,]+),", txt, re.M))
    pos = re.findall(r"\\(an\d|pos\([^)]*\)|move\()", txt)
    lines = [x for l in txt.splitlines() if l.startswith("Dialogue")   # one screen line = between \N breaks
             for x in re.split(r"\\[Nn]", re.sub(r"\{[^}]*\}", "", l.rsplit(",,", 1)[-1]))]
    longest = max((len(l) for l in lines), default=0)
    return {"styles_used": sorted(styles), "position_overrides": len(pos), "longest_line_chars": longest}

def sheets(video, times, out, name, cols=6, w=320):
    from PIL import Image, ImageDraw
    times = times[:36]
    if not times: return None
    rows = (len(times) + cols - 1) // cols; h = int(w * 9 / 16)
    s = Image.new("RGB", (cols * w, rows * h)); dr = ImageDraw.Draw(s)
    for i, t in enumerate(times):
        f = out / f"_f{i}.jpg"
        sh(["ffmpeg", "-v", "error", "-y", "-ss", f"{max(t,0):.2f}", "-i", video, "-frames:v", "1", "-vf", f"scale={w}:{h}", f])
        if f.exists(): s.paste(Image.open(f), ((i % cols) * w, (i // cols) * h)); f.unlink()
        dr.text(((i % cols) * w + 4, (i // cols) * h + 4), f"{t:.2f}", fill="yellow")
    p = out / name; s.save(p, quality=88); return str(p)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("video"); ap.add_argument("--ass"); ap.add_argument("--voice"); ap.add_argument("--music"); ap.add_argument("--out")
    a = ap.parse_args()
    out = Path(a.out or Path(a.video).with_suffix("").as_posix() + "_CRITIC"); out.mkdir(parents=True, exist_ok=True)
    D = duration(a.video)
    ys, cuts = luma_series(a.video)
    rep = {"video": a.video, "duration": round(D, 2),
           "hard_cuts": [{"t": round(t, 2), "score": round(s, 1)} for t, s in cuts],
           "flicker_at": flicker(ys), "transition_clusters_at": transition_density(cuts, ys)}
    aud, wav = audio_checks(a.video, out, a.voice); rep["audio"] = aud; rep["audio"]["measured_on"] = "voice stem" if a.voice else "mix (noise floor includes music — treat as indicative)"
    rep["dnsmos_voice" if a.voice else "dnsmos_mix"] = dnsmos(wav, out)
    rep["stems"] = stems_checks(a.voice, a.music)
    rep["subs"] = subs_checks(a.ass)
    oc = sh([sys.executable, OFTV_CHECK, a.video, "--quick"])
    rep["oftv_check"] = [l.strip() for l in oc.stdout.splitlines() if re.search(r"✅|❌|⚠️|ВЕРДИКТ", l)][:30]
    # review frames: around every cut / flicker / cluster (before, at, after) + every 8 s
    pts = sorted(set([t for c in rep["hard_cuts"] for t in (c["t"] - 0.25, c["t"], c["t"] + 0.25)] +
                     [t for x in rep["flicker_at"] + rep["transition_clusters_at"] for t in (x, x + 0.4, x + 0.8)]))
    rep["cuts_sheet"] = sheets(a.video, pts, out, "cuts_sheet.jpg")
    rep["timeline_sheet"] = sheets(a.video, list(np.arange(0.5, D, max(D / 30, 3))), out, "timeline_sheet.jpg")
    wav.unlink(missing_ok=True)
    # hard gates
    fails = []
    if rep["flicker_at"]: fails.append(f"Блимання яскравості: {rep['flicker_at']}")
    if a.voice and aud["clicks"]: fails.append(f"Клацання/обрізані краї звуку: {aud['clicks'][:10]}")
    if a.voice and aud["floor_p10_db"] > -50: fails.append(f"Шум між фразами високий ({aud['floor_p10_db']} dBFS, треба < -50)")
    st = rep["stems"] or {}
    if st.get("voice_over_music_min_db", 99) < 12: fails.append(f"Музика місцями заглушує голос (мін. {st['voice_over_music_min_db']} dB, треба ≥ 12)")
    if st.get("music_spread_db", 0) > 4: fails.append(f"Музика «гуляє» ({st['music_spread_db']} dB розкиду, треба ≤ 4)")
    sb = rep["subs"] or {}
    if sb and (len(sb["styles_used"]) > 1 or sb["position_overrides"]): fails.append(f"Субтитри стрибають: стилі {sb['styles_used']}, позиційних оверрайдів {sb['position_overrides']}")
    if sb and sb["longest_line_chars"] > 42: fails.append(f"Задовгий рядок субтитрів ({sb['longest_line_chars']} симв.)")
    dn = rep.get("dnsmos_voice") or {}
    if dn.get("ovrl", 9) < 2.8: fails.append(f"Голос DNSMOS {dn.get('ovrl')} < 2.8 — обробка псує голос")
    if any("❌" in l for l in rep["oftv_check"]): fails.append("oftv-check має ❌ — див. oftv_check")
    rep["auto_fails"] = fails
    (out / "report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    md = ["# Звіт критика (автоматичний етап)", f"Відео: {a.video} ({D:.1f} с)", "", "## Автоматичні провали" if fails else "## Автоматичні гейти пройдені"]
    md += [f"- {f}" for f in fails]
    md += ["", f"DNSMOS: {rep.get('dnsmos_voice') or rep.get('dnsmos_mix')} (голос ≥ 2.8 — норма)", f"Підозрілі місця для огляду (кластери подій): {rep['transition_clusters_at']}", f"Стеми: {rep['stems']}", f"Субтитри: {rep['subs']}", f"Різкі стики: {rep['hard_cuts']}",
           "", "## oftv-check", *[f"- {l}" for l in rep["oftv_check"]], "", f"Кадри стиків: {rep['cuts_sheet']}", f"Кадри по таймлайну: {rep['timeline_sheet']}"]
    (out / "report.md").write_text("\n".join(md), encoding="utf-8")
    print("\n".join(md))

if __name__ == "__main__":
    main()
