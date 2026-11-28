"""AutoEdit worker — ağır işlemleri ayrı bir Python ortamında (venv) yürütür.

Kullanım:  python worker.py <komut> <girdi.json> <çıktı.json>
Komutlar:  probe | sync | mixdown | mics | repeats | pauses | speech | concepts | visuals | wordcut | content | publish | faces | stills | color | creative
Girdi JSON'u {"cfg": {...}, ...komuta özel alanlar} içerir.
Loglar stdout'a satır satır yazılır; sonuç çıktı dosyasına JSON olarak yazılır.
"""
import json
import os
import sys
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from common import progress  # noqa: E402


def log(msg):
    print(msg, flush=True)


def main():
    cmd, inp, outp = sys.argv[1], sys.argv[2], sys.argv[3]
    with open(inp, encoding="utf-8") as f:
        req = json.load(f)
    cfg = req["cfg"]
    try:
        if cmd == "probe":
            from common import probe
            res = {"items": [probe(p, cfg) for p in req["paths"]]}
        elif cmd == "sync":
            from sync import matrix
            res = matrix(req["videos"], req["audios"], cfg, log)
        elif cmd == "mixdown":
            from mix import mixdown
            res = mixdown(req["sources"], req["out"], req["duration"], cfg, log)
        elif cmd == "mics":
            from mics import detect
            res = detect(req["tracks"], req["duration"], cfg, log)
        elif cmd == "repeats":
            from repeats import detect_file
            res = detect_file(req["path"], cfg, log)
        elif cmd == "pauses":
            from pauses import detect_file as detect_pauses
            res = detect_pauses(req["path"], cfg, log)
        elif cmd == "faces":
            from color import face_stats
            res = {"stats": {}}
            for i, p in enumerate(req["paths"], 1):
                try:
                    res["stats"][p] = face_stats(p, cfg)
                except Exception as exc:
                    log(f"  {os.path.basename(p)}: yüz analizi yapılamadı ({exc})")
                progress(i / len(req["paths"]))
        elif cmd == "stills":
            from color import extract_still
            res = {"files": []}
            for i, j in enumerate(req["jobs"], 1):
                try:
                    res["files"].append(extract_still(j["path"], j["t"], j["out"], cfg))
                except Exception as exc:
                    log(f"  kare alınamadı: {exc}")
                    res["files"].append(None)
                progress(i / len(req["jobs"]))
        elif cmd == "publish":
            from publish import make
            pack = make(req["segments"], req["duration"], cfg, log)
            res = {"pack": pack}
        elif cmd == "speech":
            from speech import analyze
            res = analyze(req["path"], cfg, log)
        elif cmd == "concepts":
            from concepts import find, to_markdown
            items = find(req["segments"], cfg, log)
            res = {"concepts": items, "markdown": to_markdown(items, req.get("title", ""))}
        elif cmd == "visuals":
            from visuals import find, to_csv, to_markdown
            items = find(req["segments"], cfg, log)
            res = {"items": items, "markdown": to_markdown(items, req.get("title", "")), "csv": to_csv(items)}
        elif cmd == "wordcut":
            from wordcut import find, settings
            res = {"word_cuts": find(req["words"], req["segments"], cfg, log), "word_cut_cfg": settings(cfg)}
        elif cmd == "content":
            from content import find, settings
            res = {"content_blocks": find(req["segments"], cfg, log, req.get("examples")),
                   "content_cfg": settings(cfg)}
        elif cmd == "creative":
            from creative import generate
            res = generate(req, cfg, log)
        elif cmd == "color":
            from color import analyze_clip
            res = {"clips": {}}
            for i, p in enumerate(req["paths"], 1):
                try:
                    res["clips"][p] = analyze_clip(p, cfg, log)
                except Exception as exc:
                    log(f"  {os.path.basename(p)} analiz edilemedi: {exc}")
                progress(i / len(req["paths"]))
        else:
            raise ValueError(f"Bilinmeyen komut: {cmd}")
        res["ok"] = True
    except Exception as exc:
        traceback.print_exc()
        res = {"ok": False, "error": str(exc)}
    with open(outp, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False)
    sys.exit(0 if res["ok"] else 1)


if __name__ == "__main__":
    main()
