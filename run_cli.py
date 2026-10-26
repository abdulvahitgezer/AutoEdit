#!/usr/bin/env python3
"""AutoEdit komut satırı — Resolve açıkken terminalden çalıştırın (Studio, harici scripting açık).

Örnekler:
  python3 run_cli.py ~/Cekimler/Bolum12                       # tüm adımlar
  python3 run_cli.py ~/Cekimler/Bolum12 --steps analyze roughcut --mode mark
  python3 run_cli.py ~/Movies/AutoEdit/podcast --source timeline   # açık timeline'ı kaynak al
  python3 run_cli.py ~/Cekimler/Bolum12 --undo-organize        # son taşımayı geri al
"""
import argparse
import glob
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from autoedit import classify, config  # noqa: E402
from autoedit.pipeline import STEP_ORDER, Pipeline  # noqa: E402
from autoedit.resolve_ops import ResolveContext, connect  # noqa: E402
from autoedit.util import Log  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description="AutoEdit — Resolve ön kurgu otomasyonu")
    ap.add_argument("root", help="Ham dosyaların bulunduğu proje klasörü")
    ap.add_argument("--steps", nargs="+", choices=STEP_ORDER, default=STEP_ORDER)
    ap.add_argument("--source", choices=["folder", "timeline"], default="folder",
                    help="folder = ham klasörden montaj kur, timeline = Resolve'da açık timeline'ı kullan")
    ap.add_argument("--mode", choices=["cut", "shorten", "mark"], help="Kaba kurgu tercihi")
    ap.add_argument("--min-silence", type=int, help="Min. sessizlik (kare)")
    ap.add_argument("--head", type=int, help="Kelime başı koruma (kare)")
    ap.add_argument("--tail", type=int, help="Kelime sonu koruma (kare)")
    ap.add_argument("--disk", choices=["move", "copy", "none"], help="Klasörleme modu")
    ap.add_argument("--model", help="Whisper modeli (large-v3, large-v3-turbo, medium...)")
    ap.add_argument("--config", help="Ek config.json")
    ap.add_argument("--undo-organize", action="store_true", help="Son klasörleme taşımasını geri al")
    a = ap.parse_args()

    root = os.path.abspath(os.path.expanduser(a.root))
    if a.undo_organize:
        manifests = sorted(glob.glob(os.path.join(root, "_AutoEdit", "organize_manifest_*.json")))
        if not manifests:
            sys.exit("Geri alınacak klasörleme bulunamadı")
        classify.undo_organize(manifests[-1])
        os.rename(manifests[-1], manifests[-1] + ".geri_alindi")
        from autoedit.util import State
        st = State(root)
        for k in ("categories", "takes", "analysis", "cut", "source_timeline"):
            st.data.pop(k, None)
        st.save()
        return

    cfg = config.load(a.config)
    if a.mode:
        cfg["speech"]["mode"] = a.mode
    if a.disk:
        cfg["organize"]["disk_mode"] = a.disk
    if a.model:
        cfg["speech"]["whisper_model"] = a.model
    for opt, key in ((a.min_silence, "min_silence_frames"), (a.head, "head_guard_frames"), (a.tail, "tail_guard_frames")):
        if opt is not None:
            cfg["speech"][key] = opt
    os.makedirs(root, exist_ok=True)
    log = Log()
    ctx = ResolveContext(connect())
    # Terminalde onay ekranı yok: güvenli adaylar kesilir, şüpheliler sarı marker olarak kalır
    Pipeline(ctx, cfg, root, log).run(a.steps, source=a.source)


if __name__ == "__main__":
    main()
