"""Senaryo fikstürleri: N kamera + M mikrofon, konuşmacılar sırayla konuşur.

Gerçeğe yakın olsun diye: her mikrofon kendi konuşmacısını güçlü, diğerlerini zayıf (bleed)
alır; her kamera ve mikrofon farklı bir anda kayda başlar.
"""
import json
import os
import subprocess

import numpy as np
from scipy import signal
from scipy.io import wavfile

SR = 48000
DUR = 40.0
# (başlangıç, bitiş, konuşmacı) — aradaki boşluklar sessizlik
TURNS = [(0.6, 6.0, 0), (6.4, 9.0, 1), (11.5, 18.0, 0), (18.3, 22.0, 2), (25.0, 31.0, 1), (31.4, 38.5, 0)]


def _voice(seed, spans):
    rng = np.random.default_rng(seed)
    n = int(DUR * SR)
    x = signal.sosfilt(signal.butter(4, [150 + 40 * seed, 2800], btype="band", fs=SR, output="sos"),
                       rng.standard_normal(n))
    t = np.arange(n) / SR
    x *= 0.55 + 0.45 * np.sin(2 * np.pi * (3.5 + seed * 0.4) * t)
    x *= np.repeat(rng.uniform(0.35, 1.0, int(DUR * 3) + 1), SR // 3)[:n]
    mask = np.zeros(n)
    for s, e in spans:
        mask[int(s * SR):int(e * SR)] = 1
    mask = np.convolve(mask, np.ones(480) / 480, mode="same")  # 10 ms yumuşak geçiş
    return 0.25 * x * mask / np.abs(x).max()


def make(out, n_cams, n_spk, mic_for_offscreen=False):
    """n_spk konuşmacı, her birine bir mikrofon. Kamera sayısı n_cams.
    Dönüş: gerçek başlangıç zamanları (referans saatte) — test doğrulaması için."""
    os.makedirs(out, exist_ok=True)
    rng = np.random.default_rng(42)
    turns = [(s, e, k % n_spk) for s, e, k in TURNS]
    voices = [_voice(k + 1, [(s, e) for s, e, kk in turns if kk == k]) for k in range(n_spk)]
    room = sum(voices)
    truth = {}
    # mikrofonlar: referans saatte farklı başlangıçlar (negatif = kayda erken başladı)
    mic_starts = [-1.20, -0.35, -2.05][:n_spk]
    for k in range(n_spk):
        sig = voices[k] + 0.08 * (room - voices[k]) + 0.002 * rng.standard_normal(len(room))
        start = mic_starts[k]  # referans t=0'dan önce başladı: başına sessizlik ekle
        sig = np.concatenate([0.002 * rng.standard_normal(int(-start * SR)), sig])
        name = "mic_kamera_arkasi.wav" if (mic_for_offscreen and k == 1) else f"mic_konusmaci{k + 1}.wav"
        wavfile.write(os.path.join(out, name), SR, (sig * 32767).astype(np.int16))
        truth[name] = start
    cam_starts = [1.10, 0.40, 1.85, 0.75][:n_cams]
    for c in range(n_cams):
        start = cam_starts[c]  # referans t=start'ta kayda başladı
        cut = room[int(start * SR):]
        cam = signal.sosfilt(signal.butter(2, 5000, fs=SR, output="sos"), cut) * 0.5
        cam = cam + 0.01 * rng.standard_normal(len(cam))
        wav = os.path.join(out, f"_cam{c}.wav")
        wavfile.write(wav, SR, (np.clip(cam, -1, 1) * 32767).astype(np.int16))
        name = "GENEL_PLAN.mp4" if (n_cams > 1 and c == n_cams - 1) else f"CAM{c + 1}_C001.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                        f"testsrc2=size=640x360:rate=25:duration={len(cam) / SR:.3f}", "-i", wav,
                        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac",
                        "-shortest", os.path.join(out, name)], check=True)
        os.remove(wav)
        truth[name] = start
    open(os.path.join(out, "bgm_jenerik.mp3"), "wb").close()
    with open(os.path.join(out, "_truth.json"), "w") as f:
        json.dump(truth, f)
    return truth, turns
