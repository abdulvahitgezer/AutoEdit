"""Loglama, durum dosyası ve worker çağırma. Sadece stdlib."""
import json
import os
import signal
import subprocess
import threading
import tempfile
import time

from . import config as _config

WORKER_DIR = os.path.join(_config.PKG_ROOT, "worker")


PROGRESS_TAG = "@@PROGRESS "

# Çalışan worker süreci ve iptal isteği (paneldeki Durdur düğmesi için)
_ACTIVE = {"proc": None, "cancelled": False}


class Cancelled(BaseException):  # adımlardaki "except Exception" bloklarına takılmasın
    """Kullanıcı çalışan adımı durdurdu."""


def reset_cancel():
    _ACTIVE["cancelled"] = False


def check_cancel():
    if _ACTIVE["cancelled"]:
        raise Cancelled("Kullanıcı durdurdu")


def cancel_worker():
    """İptal iste ve çalışan worker'ı (ve başlattığı ffmpeg gibi alt süreçleri) sonlandır."""
    _ACTIVE["cancelled"] = True
    proc = _ACTIVE["proc"]
    if proc is None or proc.poll() is not None:
        return

    def kill(sig):
        try:
            os.killpg(proc.pid, sig)
        except (ProcessLookupError, PermissionError, OSError):
            pass

    kill(signal.SIGTERM)
    t = threading.Timer(3.0, lambda: proc.poll() is None and kill(signal.SIGKILL))
    t.daemon = True
    t.start()


class Log:
    def __init__(self, sink=None):
        self.sinks = [sink or print]
        self.file = None
        self.progress = None  # worker ilerlemesi (0-1) için geri çağrı; Pipeline bağlar

    def attach_file(self, path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self.file = open(path, "a", encoding="utf-8")

    def __call__(self, msg):
        line = f"[{time.strftime('%H:%M:%S')}] {msg}"
        for s in self.sinks:
            try:
                s(line)
            except Exception:
                pass
        if self.file:
            self.file.write(line + "\n")
            self.file.flush()


class State:
    """Proje klasöründeki _AutoEdit/state.json — adımlar arası paylaşılan bilgi."""

    def __init__(self, root):
        self.root = root
        self.dir = os.path.join(root, "_AutoEdit")
        self.path = os.path.join(self.dir, "state.json")
        self.data = {}
        if os.path.exists(self.path):
            with open(self.path, encoding="utf-8") as f:
                self.data = json.load(f)

    def __getitem__(self, k):
        return self.data[k]

    def get(self, k, default=None):
        return self.data.get(k, default)

    def __setitem__(self, k, v):
        self.data[k] = v
        self.save()

    def save(self):
        os.makedirs(self.dir, exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=2)

    def file(self, *parts):
        p = os.path.join(self.dir, *parts)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        return p


def has_analysis(root):
    """root'ta analiz (transkript) var mı: _AutoEdit/state.json'daki analysis dosyası mevcut mu."""
    st = os.path.join(root, "_AutoEdit", "state.json")
    if not os.path.exists(st):
        return False
    try:
        with open(st, encoding="utf-8") as f:
            p = json.load(f).get("analysis")
    except (OSError, ValueError):
        return False
    return bool(p and os.path.exists(p))


def find_project_root(media_paths, timeline_names, current_tl=None, extra_dirs=(), depth=6):
    """Açık Resolve projesinin AutoEdit klasörünü bulur: projedeki medyanın üst klasörlerinde ve extra_dirs'in
    (ör. ~/Movies/AutoEdit) alt klasörlerinde _AutoEdit/state.json arar. Analizi olan, analiz/kaynak timeline'ı bu
    projede bulunan ve medyanın üstünde duran klasör önce gelir. Dönüş: (klasör, analiz var mı) ya da None."""
    cands = {}
    for p in media_paths:
        d = os.path.dirname(os.path.abspath(p or "")) if p else ""
        for _ in range(depth):
            if not d or d == os.path.dirname(d):
                break
            cands.setdefault(d, 2)  # medyanın üstünde: güçlü ipucu
            d = os.path.dirname(d)
    for base in extra_dirs:
        try:
            for name in os.listdir(base):
                cands.setdefault(os.path.join(base, name), 0)
        except OSError:
            continue
    names = set(timeline_names or [])
    best = None
    for d, score in cands.items():
        st = os.path.join(d, "_AutoEdit", "state.json")
        if not os.path.exists(st):
            continue
        try:
            with open(st, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            continue
        tls = {data.get("analysis_timeline"), data.get("source_timeline")} - {None}
        an = bool(data.get("analysis") and os.path.exists(data["analysis"]))
        score += (4 if an else 0) + (2 if tls & names else 0) + (1 if current_tl and current_tl in tls else 0)
        if not (tls & names) and score < 6:  # başka projenin klasörü olabilir
            continue
        if best is None or score > best[0]:
            best = (score, d, an)
    return (best[1], best[2]) if best else None


def run_worker(cfg, cmd, payload, log):
    """Worker'ı ayrı Python ortamında çalıştırır, logları canlı aktarır, sonucu döndürür."""
    check_cancel()
    py = cfg["worker_python"]
    if not os.path.exists(py):
        raise RuntimeError(f"Worker Python bulunamadı: {py}\nÖnce install.sh'yi çalıştırın.")
    with tempfile.TemporaryDirectory() as tmp:
        inp, outp = os.path.join(tmp, "in.json"), os.path.join(tmp, "out.json")
        with open(inp, "w", encoding="utf-8") as f:
            json.dump(dict(payload, cfg=cfg), f, ensure_ascii=False)
        env = dict(os.environ)
        env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:" + env.get("PATH", "")
        env["PYTHONIOENCODING"] = "utf-8"
        env.pop("PYTHONPATH", None)  # Resolve'un modül yolu worker'a karışmasın
        env.pop("PYTHONHOME", None)
        key_env = cfg.get("concepts", {}).get("api_key_env", "ANTHROPIC_API_KEY")
        if not env.get(key_env):
            key = _read_key_file()
            if key:
                env[key_env] = key
        proc = subprocess.Popen([py, os.path.join(WORKER_DIR, "worker.py"), cmd, inp, outp],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env,
                                text=True, encoding="utf-8", errors="replace",
                                start_new_session=True)  # durdurulunca alt süreçleriyle birlikte sonlandırılabilsin
        _ACTIVE["proc"] = proc
        tail, in_tb = [], False
        for line in proc.stdout:
            line = line.rstrip()
            if PROGRESS_TAG in line:  # ilerleme bildirimi; başka bir çıktının (tqdm) arkasına yapışmış olabilir
                line, _, val = line.partition(PROGRESS_TAG)
                if log.progress:
                    try:
                        log.progress(float(val.split()[0]))
                    except (ValueError, IndexError):
                        pass
                line = line.rstrip()
            if line:
                tail = (tail + [line])[-30:]
                in_tb = in_tb or line.startswith("Traceback")
                if not in_tb:  # hata ayrıntısı sonuç mesajında zaten var
                    log("   " + line)
        proc.wait()
        _ACTIVE["proc"] = None
        check_cancel()
        if not os.path.exists(outp):
            raise RuntimeError(f"Worker '{cmd}' sonuç üretmedi:\n" + "\n".join(tail))
        with open(outp, encoding="utf-8") as f:
            res = json.load(f)
    if not res.get("ok"):
        raise RuntimeError(f"Worker '{cmd}' hatası: {res.get('error')}")
    return res


def has_api_key(cfg):
    """Claude API anahtarı ortam değişkeninde, ayarlarda ya da anthropic_key dosyasında var mı."""
    cc = cfg.get("concepts", {})
    return bool(os.environ.get(cc.get("api_key_env", "ANTHROPIC_API_KEY")) or cc.get("api_key") or _read_key_file())


def claude_available(cfg):
    """Claude'a bağlanılabilir mi: API anahtarı var ya da Claude hesabı (claude komutu) kullanılabilir."""
    return has_api_key(cfg) or cfg.get("concepts", {}).get("provider", "auto") != "anthropic"


def _read_key_file():
    """~/Library/Application Support/AutoEdit/anthropic_key dosyasından API anahtarı."""
    p = os.path.join(_config.APP_DIR, "anthropic_key")
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            return f.read().strip()
    return None
