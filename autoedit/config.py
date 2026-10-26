"""Ayar yükleme. Sadece standart kütüphane kullanır (Resolve'un Python'unda çalışır)."""
import copy
import json
import os

APP_DIR = os.path.expanduser("~/Library/Application Support/AutoEdit")
USER_CONFIG = os.path.join(APP_DIR, "config.json")
PKG_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_CONFIG = os.path.join(PKG_ROOT, "config.default.json")


def _merge(base, override):
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = v
    return base


def load(path=None):
    with open(DEFAULT_CONFIG, encoding="utf-8") as f:
        cfg = json.load(f)
    for p in (USER_CONFIG, path):
        if p and os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                _merge(cfg, json.load(f))
    for key in ("worker_python", "ffmpeg", "ffprobe"):
        cfg[key] = os.path.expanduser(cfg[key])
    # Homebrew Intel Mac yolu için geri dönüş
    for key in ("ffmpeg", "ffprobe"):
        if not os.path.exists(cfg[key]):
            alt = "/usr/local/bin/" + key
            if os.path.exists(alt):
                cfg[key] = alt
    return cfg


def save_user(cfg):
    os.makedirs(APP_DIR, exist_ok=True)
    data = copy.deepcopy(cfg)
    with open(USER_CONFIG, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
