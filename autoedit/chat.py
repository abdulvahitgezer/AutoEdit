"""Genel bakış sayfasındaki Claude sohbeti: proje özelinde serbest istekler.

Claude Code (`claude` komutu) proje klasöründe çalıştırılır; sohbet <proje>/_AutoEdit/claude_sohbet.json
içinde saklanır ve aynı projede `--resume` ile devam eder. "Değişiklik yapabilsin" kapalıyken Claude
yalnızca dosya okuyabilir; açıkken komut çalıştırabilir (Resolve'a dışarıdan bağlanmak dahil) ve dosya
yazabilir. Sadece stdlib.
"""
import glob
import json
import os
import re
import shutil
import signal
import subprocess
import threading
import time

from . import config as _config
from .util import _read_key_file

HISTORY = "claude_sohbet.json"
READ_TOOLS = ["Read", "Glob", "Grep"]
WRITE_TOOLS = ["Bash", "Read", "Glob", "Grep", "Edit", "Write"]
RESOLVE_PY = "/Library/Frameworks/Python.framework/Versions/3.12/bin/python3"
RESOLVE_MODULES = "/Library/Application Support/Blackmagic Design/DaVinci Resolve/Developer/Scripting/Modules"
RESOLVE_LIB = "/Applications/DaVinci Resolve/DaVinci Resolve.app/Contents/Libraries/Fusion/fusionscript.so"

SYSTEM = """Sen Caesar'ın proje asistanısın. Caesar (eski adı AutoEdit), DaVinci Resolve Studio için bir ön kurgu eklentisi; kullanıcı bir
video kurgucusu ve seninle Resolve'daki Caesar panelinden, şu an açık olan proje hakkında konuşuyor.
Kullanıcıya her zaman Türkçe, kısa ve açık cevap ver; teknik terimleri gerektiği kadar kullan.

PROJE
- Proje klasörü (çalışma dizinin): {root}
- Caesar çıktıları: {root}/_AutoEdit (state.json = adımların durumu ve dosya yolları, autoedit.log = kayıt,
  transkript/ = SRT ve metin kurgu, analiz dosyası = Whisper kelime zamanları, sessizlikler, adaylar)
- Analiz dosyası: {analysis}
- Resolve projesi: {project} · açık timeline: {timeline} ({fps} fps)
- Projedeki timeline'lar: {timelines}
- {running}

AUTOEDIT
- Eklentinin kurulu kodu (sadece oku, değiştirme): {app}  — autoedit/ (panel tarafı, Resolve API işlemleri
  resolve_ops.py'de), worker/ (Whisper, ses analizi), config.default.json. Kullanıcı ayarları: {user_cfg}
- Adımlar: 1 Klasörleme · 2 Senkron · 3 Montaj · 4 Analiz · 5 Kaba kurgu · 6 Konuşan mikrofon · 7 Kavram ·
  8 Yayın paketi · 9 Renk. Ayrıca Metin kurgu ve Yaratıcı sayfaları var.

{access}

KURALLAR
- Medya dosyalarını (video, ses, görsel) asla silme, taşıma ya da üzerine yazma.
- Var olan bir timeline'ı değiştirmen gerekiyorsa önce kopyasını oluştur ve kopya üzerinde çalış; kullanıcı açıkça
  "bunu değiştir" demedikçe orijinale dokunma. Yeni timeline'lara anlaşılır bir ad ver.
- Geri alınamayacak ya da büyük bir işten önce ne yapacağını bir cümleyle söyle ve kullanıcının onayını iste;
  onay bir sonraki mesajda gelir.
- Bitirince ne yaptığını, nerede bulunacağını ve doğrulamadığın şeyi kısaca söyle.
"""

ACCESS_WRITE = """ERİŞİM: Komut çalıştırabilir ve dosya yazabilirsin.
- Resolve'a dışarıdan bağlanmak için (Resolve açık olmalı; Tercihler > Sistem > Genel > External scripting = Local):
    cd "{app}" && "{py}" -c "from autoedit.resolve_ops import connect, ResolveContext; r = ResolveContext(connect()); ..."
  ResolveContext; project, mp (MediaPool), find_timeline(ad), duplicate_timeline, read_timeline, timeline_fps,
  add_marker, place gibi yardımcılar sunar. Resolve API ayrıntıları: {modules}/../README.txt
- Uzun işleri arka plana atma; komutu çalıştırıp sonucunu bekle."""

ACCESS_READ = """ERİŞİM: Yalnızca dosya okuyabilirsin (komut çalıştıramaz, dosya yazamaz, Resolve'a bağlanamazsın).
Kullanıcı bir değişiklik ya da Resolve işlemi isterse, ne yapacağını anlat ve sohbet kutusunun altındaki
"Claude değişiklik yapabilsin" seçeneğini açıp isteği yeniden göndermesini söyle."""


def find_cli(cfg):
    """`claude` komutunun yolu: ayardaki yol → PATH → Claude masaüstü uygulamasının içindeki en yeni sürüm."""
    p = os.path.expanduser(cfg.get("claude_cli") or "")
    if p and os.path.exists(p):
        return p
    for cand in (shutil.which("claude"), os.path.expanduser("~/.claude/local/claude"),
                 os.path.expanduser("~/.local/bin/claude"), "/opt/homebrew/bin/claude", "/usr/local/bin/claude"):
        if cand and os.path.exists(cand):
            return cand
    bundled = glob.glob(os.path.expanduser(
        "~/Library/Application Support/Claude/claude-code/*/*/claude.app/Contents/MacOS/claude"))

    def ver(path):
        m = re.search(r"claude-code/([\d.]+)/", path)
        return tuple(int(x) for x in m.group(1).split(".")) if m else ()
    return max(bundled, key=ver) if bundled else None


# ---------------------------------------------------------------- geçmiş
def _history_path(root):
    return os.path.join(root, "_AutoEdit", HISTORY)


def load_history(root):
    """{"session_id": str|None, "messages": [{"role": "user"|"claude"|"tool"|"error", "text", "t"}]}"""
    try:
        with open(_history_path(root), encoding="utf-8") as f:
            h = json.load(f)
        return {"session_id": h.get("session_id"), "messages": list(h.get("messages") or [])}
    except (OSError, ValueError):
        return {"session_id": None, "messages": []}


def save_history(root, hist):
    path = _history_path(root)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(hist, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def reset_history(root):
    """Yeni sohbet: eski sohbet .eski dosyasına alınır (silinmez)."""
    path = _history_path(root)
    if os.path.exists(path):
        os.replace(path, path[:-5] + time.strftime("_%Y%m%d-%H%M%S") + ".eski.json")


# ---------------------------------------------------------------- bağlam
def project_context(rctx, root, state):
    """Sistem istemine girecek proje bilgileri. rctx None olabilir (Resolve'a ulaşılamadı)."""
    info = {"project": "?", "timeline": "?", "fps": "?", "timelines": "?"}
    if rctx is not None:
        try:
            info["project"] = rctx.project.GetName()
            tl = rctx.project.GetCurrentTimeline()
            if tl:
                info["timeline"], info["fps"] = tl.GetName(), f"{rctx.timeline_fps(tl):g}"
            names = rctx.timeline_names()
            info["timelines"] = ", ".join(names[:60]) + (f" … (+{len(names) - 60})" if len(names) > 60 else "")
        except Exception as exc:
            info["timeline"] = f"okunamadı ({exc})"
    info["analysis"] = state.get("analysis") or "yok (4. adım çalıştırılmamış)"
    return info


def system_prompt(root, ctx, allow_changes, busy):
    app = _config.PKG_ROOT
    access = (ACCESS_WRITE.format(app=app, py=RESOLVE_PY, modules=RESOLVE_MODULES) if allow_changes
              else ACCESS_READ)
    running = ("ŞU AN panelde bir Caesar adımı çalışıyor: Resolve'da timeline/medya değiştirme, sadece oku."
               if busy else "Panelde şu an çalışan bir adım yok.")
    return SYSTEM.format(root=root, app=app, user_cfg=_config.USER_CONFIG, access=access, running=running, **ctx)


# ---------------------------------------------------------------- çalıştırma
class Chat:
    """Tek bir Claude çağrısı (bir kullanıcı mesajı). Ayrı bir iş parçacığında run() çağrılır."""

    def __init__(self, cfg, root, on_event):
        """on_event(kind, text): kind = "text" | "tool" | "info". İş parçacığından çağrılır."""
        self.cfg, self.root, self.on_event = cfg, root, on_event
        self.proc = None
        self.cancelled = False

    def _cmd(self, cli, sysp, allow_changes, resume):
        model = self.cfg.get("chat", {}).get("model") or self.cfg["concepts"]["model"]
        tools = WRITE_TOOLS if allow_changes else READ_TOOLS
        cmd = [cli, "-p", "--output-format", "stream-json", "--verbose", "--model", model,
               "--append-system-prompt", sysp, "--tools", ",".join(tools),
               "--allowedTools", ",".join(tools), "--add-dir", _config.PKG_ROOT]
        if allow_changes:
            cmd += ["--permission-mode", "acceptEdits"]
        if resume:
            cmd += ["--resume", resume]
        return cmd

    def _env(self):
        env = dict(os.environ)
        env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:" + env.get("PATH", "")
        for k in ("PYTHONPATH", "PYTHONHOME"):  # Resolve'un Python ayarları Claude'un komutlarına karışmasın
            env.pop(k, None)
        env["RESOLVE_SCRIPT_API"] = os.path.dirname(RESOLVE_MODULES)
        env["RESOLVE_SCRIPT_LIB"] = RESOLVE_LIB
        cc = self.cfg.get("concepts", {})
        key_env = cc.get("api_key_env", "ANTHROPIC_API_KEY")
        key = env.get(key_env) or cc.get("api_key") or _read_key_file()
        provider = cc.get("provider", "auto")
        if provider == "claude_account" or not key:
            env.pop(key_env, None)  # Claude hesabıyla giriş kullanılsın
        else:
            env[key_env] = key
        return env

    def _summarize_tool(self, name, inp):
        inp = inp or {}
        if name == "Bash":
            s = inp.get("description") or inp.get("command", "")
        elif name in ("Read", "Edit", "Write"):
            s = os.path.relpath(inp.get("file_path", ""), self.root) if inp.get("file_path") else ""
        else:
            s = inp.get("pattern") or inp.get("path") or ""
        s = " ".join(str(s).split())
        return f"{name}: {s[:140]}" if s else name

    def _run_once(self, cmd, message, timeout):
        """Döner: (sonuç metni, session_id, hata mı)."""
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     cwd=self.root, env=self._env(), text=True, encoding="utf-8",
                                     errors="replace", start_new_session=True)
        if self.cancelled:  # Durdur, süreç başlamadan basıldı
            self.stop()
        err_buf = []
        t = threading.Thread(target=lambda: err_buf.append(self.proc.stderr.read()), daemon=True)
        t.start()
        killer = threading.Timer(timeout, self.stop)
        killer.daemon = True
        killer.start()
        try:
            self.proc.stdin.write(message)
            self.proc.stdin.close()
        except OSError:
            pass
        result, sid, is_err = None, None, False
        try:
            for line in self.proc.stdout:
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                sid = ev.get("session_id") or sid
                if ev.get("type") == "assistant":
                    for b in (ev.get("message") or {}).get("content") or []:
                        if b.get("type") == "text" and b.get("text", "").strip():
                            self.on_event("text", b["text"].strip())
                        elif b.get("type") == "tool_use":
                            self.on_event("tool", self._summarize_tool(b.get("name", ""), b.get("input")))
                elif ev.get("type") == "result":
                    result, is_err = ev.get("result") or "", bool(ev.get("is_error"))
            self.proc.wait()
        finally:
            killer.cancel()
        t.join(2)
        if self.cancelled:
            return "", sid, True
        if result is None:
            tail = ("".join(err_buf) or "").strip()[-800:]
            return f"Claude yanıt vermedi (kod {self.proc.returncode}). {tail}", sid, True
        return result, sid, is_err or self.proc.returncode != 0

    def run(self, message, session_id, sysp, allow_changes):
        """Döner: {"text", "session_id", "error"}. Kayıtlı oturum bulunamazsa yeni oturumla bir kez yeniden dener."""
        cli = find_cli(self.cfg)
        if not cli:
            return {"text": "Claude'a bağlanmak için 'claude' komutu bulunamadı. Claude masaüstü uygulamasını kurun "
                            "ya da config.json'da claude_cli yolunu verin.", "session_id": session_id, "error": True}
        timeout = float(self.cfg.get("chat", {}).get("timeout_sec", 1800))
        text, sid, err = self._run_once(self._cmd(cli, sysp, allow_changes, session_id), message, timeout)
        if err and session_id and not self.cancelled and re.search(r"no conversation found", text, re.I):
            self.on_event("info", "Önceki sohbet bu bilgisayarda bulunamadı — yeni sohbet başlatılıyor.")
            text, sid, err = self._run_once(self._cmd(cli, sysp, allow_changes, None), message, timeout)
        if err and not self.cancelled and re.search(r"login|auth", text, re.I):
            text += f"\nBir kez giriş yapın: Terminal'de \"{cli}\" komutunu çalıştırıp /login yazın."
        if self.cancelled:
            text = "Durduruldu."
        return {"text": text, "session_id": sid or session_id, "error": err}

    def stop(self):
        self.cancelled = True
        proc = self.proc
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
