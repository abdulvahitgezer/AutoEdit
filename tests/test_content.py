"""İçerik bloğu (Claude) testleri: worker yanıtının satır → zaman eşlemesi, parçalı transkript, aday üretimi.
Claude çağrılmaz; ask_json sahte yanıt döndürür.
Çalıştırma:  <venv>/bin/python tests/test_content.py
"""
import copy
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [ROOT, os.path.join(ROOT, "worker")]

import content  # noqa: E402
from autoedit import candidates as cmod  # noqa: E402
from autoedit import config  # noqa: E402

FPS = 25.0


def fake_recording():
    """60 sn kayıt: her 2 sn'de bir cümle, 20-34 sn arası çekim arası konuşma."""
    segs, words = [], []
    for k in range(30):
        t = 2.0 * k
        text = "çekim arası telefon konuşması" if 10 <= k < 17 else f"asıl anlatım cümlesi {k}"
        segs.append({"start": t, "end": t + 1.6, "text": text})
        toks = text.split()
        for j, w in enumerate(toks):
            a = t + j * 1.6 / len(toks)
            words.append({"word": " " + w, "start": a, "end": a + 1.6 / len(toks) - 0.05, "prob": 0.9})
    return {"duration": 60.0, "segments": segs, "words": words, "silences": [], "untranscribed": []}


def main():
    cfg = config.load()
    an = fake_recording()
    prompts = []

    def fake_ask(prompt, cfg_, max_tokens=4000, want="array", section="concepts"):
        prompts.append(prompt)
        assert section == "content_cut"
        return [{"first": 10, "last": 16, "type": "cekim_arasi", "confidence": 88, "reason": "telefon"},
                {"first": 3, "last": 4, "type": "editoryal", "confidence": 40, "reason": "çok kısa"},  # < 5 sn
                {"first": "x", "last": 2}]  # bozuk satır yok sayılır

    content.ask_json = fake_ask
    ex = [{"start": 0, "end": 30, "type": "cekim_arasi", "note": "kaydın başı", "before": [],
           "after": ["merhaba"], "removed": ["kamera açık mı?", "başlayalım"]}]
    blocks = content.find(an["segments"], cfg, log=lambda s: None, examples=ex)
    assert len(blocks) == 1, blocks
    b = blocks[0]
    assert (b["first"], b["last"], b["start"], b["end"]) == (10, 16, 20.0, 33.6), b
    assert ">> kamera açık mı?" in prompts[0] and "[#10 00:20 20.0-21.6s] çekim arası" in prompts[0]

    # uzun transkript parçalanır, örtüşen parçalardan gelen aynı blok birleşir
    prompts.clear()
    c2 = copy.deepcopy(cfg)
    c2["content_cut"]["chunk_chars"] = 400
    blocks = content.find(an["segments"], c2, log=lambda s: None, examples=[])
    assert len(prompts) > 1 and len(blocks) == 1 and blocks[0]["first"] == 10, (len(prompts), blocks)

    # aday: varsayılanda onay ekranında, otomatik kesilmez
    an["content_blocks"] = blocks
    cands = [c for c in cmod.build(an, cfg, FPS) if c["kind"] == "content"]
    assert len(cands) == 1 and not cands[0]["safe"] and not cands[0]["approved"], cands
    c = cands[0]
    assert 19.9 < c["cut_start"] < 20.0 and 33.5 < c["cut_end"] < 34.0, c  # sonraki kelimenin başına kadar
    assert not cmod.cut_frames(cmod.build(an, cfg, FPS), FPS, 1500), "onaysız içerik bloğu kesildi"

    c3 = copy.deepcopy(cfg)
    c3["content_cut"].update(auto_cut=True, safe_score=80)
    cands = [c for c in cmod.build(an, c3, FPS) if c["kind"] == "content"]
    assert cands[0]["safe"] and cands[0]["approved"], cands
    c3["content_cut"]["enabled"] = False
    assert not [c for c in cmod.build(an, c3, FPS) if c["kind"] == "content"]
    assert content.load_examples(), "worker/content_examples.json yok ya da boş"
    print("İÇERİK BLOĞU TESTİ BAŞARILI")


if __name__ == "__main__":
    main()
