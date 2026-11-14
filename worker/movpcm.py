"""MOV/MP4 içindeki düz PCM sesi ffmpeg'e gerek kalmadan okur.

Blackmagic kameraların tek parça çok büyük kayıtlarında (334–500 GB ProRes, ses kanalında 370 milyon
örnek) ffmpeg ses kanalının dizinini kuramıyor ve sesi hiç vermiyor; dosya ise sağlam. Ses örnekleri
sabit boyutlu PCM olduğu için konumlarını dosyanın kendi tablolarından (stsc + co64/stco) hesaplayıp
doğrudan okuyoruz. Ses biçimi (pcm_s24le vb.) ffprobe'dan gelir; o kısım çalışıyor.
"""
import struct

import numpy as np

CONTAINERS = {b"moov", b"trak", b"mdia", b"minf", b"stbl", b"edts"}
DTYPES = {"pcm_s16le": ("<i2", 2), "pcm_s16be": (">i2", 2), "pcm_s32le": ("<i4", 4), "pcm_s32be": (">i4", 4),
          "pcm_f32le": ("<f4", 4), "pcm_f32be": (">f4", 4), "pcm_s24le": ("s24le", 3), "pcm_s24be": ("s24be", 3)}


def _atoms(f, start, end):
    pos = start
    while pos + 8 <= end:
        f.seek(pos)
        size, kind = struct.unpack(">I4s", f.read(8))
        head = 8
        if size == 1:
            size = struct.unpack(">Q", f.read(8))[0]
            head = 16
        elif size == 0:
            size = end - pos
        if size < head:
            return
        yield kind, pos + head, pos + size
        pos += size


def _find_moov(f, file_size):
    for kind, a, b in _atoms(f, 0, file_size):
        if kind == b"moov":
            return a, b
    raise ValueError("moov bulunamadı")


def sound_track(path):
    """İlk ses kanalının tablosu: {"rate", "chunks": [(dosya konumu, örnek sayısı)], "frame_bytes"}."""
    with open(path, "rb") as f:
        f.seek(0, 2)
        a, b = _find_moov(f, f.tell())
        for kind, ta, tb in _atoms(f, a, b):
            if kind != b"trak":
                continue
            info = {}

            def walk(x, y):
                for k, p, q in _atoms(f, x, y):
                    if k in CONTAINERS:
                        walk(p, q)
                    elif k not in info:  # minf'teki ikinci hdlr (veri işleyici) mdia'nınkini ezmesin
                        f.seek(p)
                        info[k] = f.read(q - p)
            walk(ta, tb)
            hdlr = info.get(b"hdlr", b"")
            if len(hdlr) < 12 or hdlr[8:12] != b"soun":
                continue
            mdhd = info[b"mdhd"]
            rate = struct.unpack(">I", mdhd[12:16] if mdhd[0] == 0 else mdhd[20:24])[0]
            stsz = info[b"stsz"]
            frame_bytes, count = struct.unpack(">II", stsz[4:12])
            if frame_bytes == 0:
                raise ValueError("ses örnek boyutları sabit değil")
            # QuickTime ses tanımında stsz örnek boyutu çoğu zaman 1 yazılır (eski biçim); gerçek boyut
            # ses biçiminden hesaplanır, burada yalnız "sabit" olduğu bilgisi kullanılır.
            stsc = info[b"stsc"]
            n = struct.unpack(">I", stsc[4:8])[0]
            runs = [struct.unpack(">III", stsc[8 + 12 * i:20 + 12 * i]) for i in range(n)]
            if b"co64" in info:
                c = info[b"co64"]
                m = struct.unpack(">I", c[4:8])[0]
                offs = struct.unpack(f">{m}Q", c[8:8 + 8 * m])
            else:
                c = info[b"stco"]
                m = struct.unpack(">I", c[4:8])[0]
                offs = struct.unpack(f">{m}I", c[8:8 + 4 * m])
            chunks, left = [], count
            for i, off in enumerate(offs):
                per = next(r[1] for r in reversed(runs) if r[0] <= i + 1)
                per = min(per, left)
                chunks.append((off, per))
                left -= per
                if left <= 0:
                    break
            return {"rate": rate, "chunks": chunks, "frame_bytes": frame_bytes}
    raise ValueError("ses kanalı yok")


def _decode(buf, codec, channels):
    kind, width = DTYPES[codec]
    if kind.startswith("s24"):
        b = np.frombuffer(buf, np.uint8).reshape(-1, 3).astype(np.int32)
        x = (b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)) if kind == "s24le" else \
            (b[:, 2] | (b[:, 1] << 8) | (b[:, 0] << 16))
        x = np.where(x >= 1 << 23, x - (1 << 24), x).astype(np.float32) / (1 << 23)
    else:
        x = np.frombuffer(buf, kind).astype(np.float32)
        if kind[1] == "i":
            x /= float(1 << (8 * width - 1))
    return x.reshape(-1, channels).mean(axis=1)


def load(path, sr, codec, channels, start=None, duration=None):
    """Mono float32, sr örnekleme hızında. codec/channels ffprobe'dan."""
    if codec not in DTYPES:
        raise ValueError(f"desteklenmeyen ses biçimi: {codec}")
    t = sound_track(path)
    rate, fb = t["rate"], DTYPES[codec][1] * channels
    if t["frame_bytes"] not in (1, fb):
        raise ValueError("ses örnek boyutu biçimle uyuşmuyor")
    s0 = int(round((start or 0) * rate))
    s1 = s0 + int(round(duration * rate)) if duration is not None else None
    step = rate / sr
    out, pos, carry = [], 0, np.zeros(0, np.float32)
    with open(path, "rb") as f:
        for off, n in t["chunks"]:
            a, b = max(s0, pos), n + pos if s1 is None else min(s1, pos + n)
            if b > a:
                f.seek(off + (a - pos) * fb)
                x = np.concatenate([carry, _decode(f.read((b - a) * fb), codec, channels)])
                if float(step).is_integer():  # 48000 → 16000 gibi: blok ortalaması
                    k = int(step)
                    usable = len(x) // k * k
                    out.append(x[:usable].reshape(-1, k).mean(axis=1))
                    carry = x[usable:]
                else:
                    out.append(x)
            pos += n
            if s1 is not None and pos >= s1:
                break
    y = np.concatenate(out) if out else np.zeros(0, np.float32)
    if not float(step).is_integer() and len(y):
        y = np.interp(np.arange(0, len(y), step), np.arange(len(y)), y).astype(np.float32)
    return y.astype(np.float32)
