"""Yaratıcı sekmesi: cümle + komut → (sahte) Claude yanıtı → PNG / ProRes 4444 MOV → claude assetler → timeline.

Claude çağrılmaz; hazır bir SVG yanıtı kullanılır. Çizim için worker ortamındaki resvg-py gerekir.
Çalıştırma:  <worker venv>/bin/python tests/test_creative.py <çalışma_klasörü>
"""
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [ROOT, os.path.join(ROOT, "worker"), HERE]

import creative as wcreative  # noqa: E402  (worker tarafı)
import test_pipeline_mock as tpm  # noqa: E402
from autoedit import creative, util  # noqa: E402
from autoedit.resolve_ops import ResolveContext  # noqa: E402

SVG = """<svg xmlns="http://www.w3.org/2000/svg" width="640" height="360" viewBox="0 0 640 360">
  <g id="card"><rect x="60" y="240" width="520" height="80" rx="14" fill="#14213d" opacity="0.85"/></g>
  <g id="title"><text x="80" y="292" font-family="Helvetica Neue, Arial, sans-serif" font-size="34"
     fill="#fca311">Özgürlük ve hak</text></g>
  <rect id="bar" x="80" y="305" width="300" height="6" fill="#fca311"/>
</svg>"""
CANNED = {"title": "Özgürlük kartı", "svg": SVG, "animations": [
    {"id": "card", "start": 0.0, "end": 0.5, "ease": "out", "from": {"opacity": 0, "y": 40}, "to": {"opacity": 1, "y": 0}},
    {"id": "title", "start": 0.3, "end": 0.8, "ease": "back", "from": {"opacity": 0, "scale": 0.8},
     "to": {"opacity": 1, "scale": 1}, "origin": [200, 280]},
    {"id": "bar", "start": 0.5, "end": 1.2, "from": {"width": 0}, "to": {"width": 300}},
    {"id": "card", "start": 1.6, "end": 2.0, "from": {"opacity": 1}, "to": {"opacity": 0}},
    {"id": "yok", "start": 0, "end": 1, "from": {"opacity": 0}, "to": {"opacity": 1}},
]}
PROMPTS = []


def fake_ask_json(prompt, cfg, **kw):
    PROMPTS.append(prompt)
    data = dict(CANNED)
    if "ANİMASYON" not in prompt:
        data.pop("animations")
    return data


def run_worker(cfg, cmd, payload, log):
    if cmd != "creative":
        return tpm.fake_run_worker(cfg, cmd, payload, log)
    req = json.loads(json.dumps(dict(payload, cfg=cfg)))  # gerçek worker gibi JSON'dan geçsin
    return dict(wcreative.generate(req, cfg, log), ok=True)


def test_keyframes():
    v = wcreative.anim_values(CANNED["animations"], 0.0)
    assert v["card"]["opacity"] == 0 and v["card"]["y"] == 40, v
    v = wcreative.anim_values(CANNED["animations"], 1.0)
    assert v["card"]["opacity"] == 1, "çıkış animasyonu başlamadan girişi ezdi"
    v = wcreative.anim_values(CANNED["animations"], 2.5)
    assert v["card"]["opacity"] == 0 and abs(v["bar"]["width"] - 300) < 1e-6, v
    assert wcreative._rate(29.97) == "30000/1001" and wcreative._rate(25.0) == "25"
    print("✓ anahtar kareler")


def ffprobe(path):
    out = subprocess.run([shutil.which("ffprobe"), "-v", "error", "-count_frames", "-select_streams", "v:0",
                          "-show_entries", "stream=pix_fmt,width,height,nb_read_frames,codec_name",
                          "-of", "json", path], capture_output=True, text=True).stdout
    return json.loads(out)["streams"][0]


def main(work):
    test_keyframes()
    fr, work = tpm.run_scenario(os.path.join(work, "creative"), 1, 2)
    wcreative.ask_json = fake_ask_json
    util.run_worker = run_worker
    rctx = ResolveContext(fr)
    log = util.Log(print)
    tl_name, segs = creative.load_transcript(rctx, tpm.CFG, work, log)
    assert tl_name.startswith("Kaba Kurgu") and segs, (tl_name, segs)

    # SRT de transkript olarak kullanılabilmeli
    srt = os.path.join(work, "_AutoEdit", "transkript", "kaba_kurgu_altyazi.srt")
    srt_segs = creative.parse_srt(srt)
    assert srt_segs and srt_segs[0]["end"] > srt_segs[0]["start"]

    segs = [{"start": 3.0, "end": 5.5, "text": "temel hak ve özgürlükler"},
            {"start": 8.0, "end": 9.0, "text": "ikinci cümle"}]
    img = creative.generate(rctx, tpm.CFG, work, tl_name, segs, 0, "sade bir kart", "image", None, True, log)
    mov = creative.generate(rctx, tpm.CFG, work, tl_name, segs, 0, "kart animasyonu", "animation", 2.0, True, log)
    out_dir = os.path.join(work, "claude assetler")
    assert os.path.dirname(img["file"]) == out_dir and img["file"].endswith(".png"), img
    assert mov["file"].endswith(".mov") and os.path.exists(mov["svg"]), mov
    assert "temel hak ve özgürlükler" in PROMPTS[0] and "sade bir kart" in PROMPTS[0]
    assert ">> [00:03] temel hak" in PROMPTS[0], "cümle bağlamda işaretlenmedi"

    st = ffprobe(mov["file"])
    assert st["codec_name"] == "prores" and st["pix_fmt"].startswith("yuva"), st
    assert int(st["nb_read_frames"]) == 50 and (st["width"], st["height"]) == (640, 360), st

    from PIL import Image
    im = Image.open(img["file"])
    assert im.size == (640, 360) and im.mode == "RGBA"
    assert im.getpixel((5, 5))[3] == 0, "arka plan şeffaf değil"
    assert im.getpixel((320, 300))[3] > 200, "kart çizilmedi"

    tl = fr.p.current
    assert tl.name == tl_name
    claude_tracks = {i: n for (t, i), n in tl.track_names.items() if t == "video" and n.startswith("Claude")}
    assert len(claude_tracks) == 2, f"aynı anda iki dosya iki ayrı Claude kanalına konmalı: {claude_tracks}"
    placed = [ti for i in claude_tracks for ti in tl.tracks["video"][i - 1]]
    assert sorted(ti.start - tpm.T0 for ti in placed) == [75, 75], [ti.start for ti in placed]  # 3.0 sn @25
    durs = sorted(ti.end - ti.start for ti in placed)
    assert durs == [50, 100], f"süreler: {durs}"  # animasyon 2 sn, görsel en az 4 sn (varsayılan)
    print(f"\n✓ Yaratıcı: {os.path.basename(img['file'])}, {os.path.basename(mov['file'])} → "
          f"{tl_name} kanallar {claude_tracks}")
    print("YARATICI TESTİ BAŞARILI")


if __name__ == "__main__":
    main(sys.argv[1])
