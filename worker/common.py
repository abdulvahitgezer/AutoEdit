"""Worker ortak yardımcıları: ffmpeg/ffprobe, ses yükleme."""
import json
import os
import shutil
import subprocess

import numpy as np


def progress(frac):
    """Panelin ilerleme kutusu için 0-1 arası oran bildirir (run_worker yakalar, loga yazılmaz)."""
    print(f"@@PROGRESS {max(0.0, min(1.0, frac)):.4f}", flush=True)


def find_tool(name, cfg):
    p = cfg.get(name)
    if p and os.path.exists(p):
        return p
    found = shutil.which(name)
    if found:
        return found
    for cand in (f"/opt/homebrew/bin/{name}", f"/usr/local/bin/{name}"):
        if os.path.exists(cand):
            return cand
    raise RuntimeError(f"{name} bulunamadı. Kurulum: brew install ffmpeg")


def run(cmd, check=True):
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if check and proc.returncode != 0:
        raise RuntimeError(f"Komut başarısız: {' '.join(cmd[:4])}...\n{proc.stderr.decode(errors='ignore')[-2000:]}")
    return proc


def probe(path, cfg):
    ffprobe = find_tool("ffprobe", cfg)
    out = run([ffprobe, "-v", "error", "-print_format", "json", "-show_streams", "-show_format", path]).stdout
    data = json.loads(out)
    info = {"path": path, "duration": float(data.get("format", {}).get("duration", 0) or 0),
            "has_video": False, "has_audio": False}
    for s in data.get("streams", []):
        if s.get("codec_type") == "video" and not info["has_video"]:
            if s.get("disposition", {}).get("attached_pic"):
                continue
            info["has_video"] = True
            info["width"], info["height"] = s.get("width"), s.get("height")
            num, _, den = (s.get("avg_frame_rate") or s.get("r_frame_rate") or "0/1").partition("/")
            try:
                info["fps"] = float(num) / float(den or 1)
            except (ValueError, ZeroDivisionError):
                info["fps"] = 0.0
        elif s.get("codec_type") == "audio" and not info["has_audio"]:
            info["has_audio"] = True
            info["sample_rate"] = int(s.get("sample_rate", 0) or 0)
            info["channels"] = s.get("channels")
    return info


def load_mono(path, sr, cfg, start=None, duration=None):
    """Herhangi bir medya dosyasının sesini float32 mono numpy dizisi olarak yükler."""
    ffmpeg = find_tool("ffmpeg", cfg)
    cmd = [ffmpeg, "-v", "error", "-nostdin"]
    if start is not None:
        cmd += ["-ss", str(start)]
    cmd += ["-i", path]
    if duration is not None:
        cmd += ["-t", str(duration)]
    cmd += ["-vn", "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"]
    raw = run(cmd).stdout
    if not raw and os.path.splitext(path)[1].lower() in (".mov", ".mp4", ".m4v"):
        # ffmpeg çok büyük kamera kayıtlarında ses kanalının dizinini kuramayıp boş dönebiliyor (Blackmagic
        # 300+ GB ProRes); düz PCM ise dosyadan doğrudan okunur.
        from movpcm import load as load_pcm
        ffprobe = find_tool("ffprobe", cfg)
        out = run([ffprobe, "-v", "error", "-select_streams", "a:0", "-show_entries",
                   "stream=codec_name,channels", "-of", "json", path]).stdout
        st = (json.loads(out).get("streams") or [{}])[0]
        if st.get("codec_name", "").startswith("pcm_"):
            return load_pcm(path, sr, st["codec_name"], int(st.get("channels") or 1), start, duration)
    return np.frombuffer(raw, dtype=np.float32).copy()


def frame_db(x, sr, hop=0.02):
    """20 ms'lik pencerelerde RMS dBFS."""
    n = max(1, int(sr * hop))
    usable = len(x) // n * n
    if usable == 0:
        return np.array([-120.0]), hop
    frames = x[:usable].reshape(-1, n)
    rms = np.sqrt(np.mean(frames.astype(np.float64) ** 2, axis=1) + 1e-12)
    return 20 * np.log10(rms + 1e-12), hop
