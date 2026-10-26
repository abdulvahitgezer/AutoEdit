"""Claude yardımcısı: JSON döndüren tek çağrı.

İki bağlantı yolu var:
  anthropic       — API anahtarı (anthropic_key dosyası ya da ANTHROPIC_API_KEY)
  claude_account  — Claude hesabı: Claude masaüstü uygulamasıyla gelen (ya da kurulu) `claude` komutu,
                    hesabınızla giriş yapılmışsa anahtar gerekmez
  auto            — anahtar varsa API, yoksa Claude hesabı
"""
import glob
import json
import os
import re
import shutil
import subprocess
import tempfile


def _version_key(path):
    m = re.search(r"claude-code/([\d.]+)/", path)
    return tuple(int(x) for x in m.group(1).split(".")) if m else ()


def find_claude_cli(cfg):
    """Claude Code komutunun yolu: ayardaki yol → PATH → Claude masaüstü uygulamasının içindeki en yeni sürüm."""
    p = os.path.expanduser(cfg.get("claude_cli") or "")
    if p and os.path.exists(p):
        return p
    for cand in (shutil.which("claude"), os.path.expanduser("~/.claude/local/claude"),
                 os.path.expanduser("~/.local/bin/claude"), "/opt/homebrew/bin/claude", "/usr/local/bin/claude"):
        if cand and os.path.exists(cand):
            return cand
    bundled = glob.glob(os.path.expanduser(
        "~/Library/Application Support/Claude/claude-code/*/*/claude.app/Contents/MacOS/claude"))
    if bundled:
        return max(bundled, key=_version_key)
    return None


def _api_key(ccfg):
    return os.environ.get(ccfg.get("api_key_env", "ANTHROPIC_API_KEY")) or ccfg.get("api_key")


def ask_text(prompt, cfg, max_tokens=4000, model=None, timeout=900):
    ccfg = cfg["concepts"]
    model = model or ccfg["model"]
    provider = ccfg.get("provider", "auto")
    key = _api_key(ccfg)
    if provider == "auto":
        provider = "anthropic" if key else "claude_account"
    if provider == "anthropic":
        if not key:
            raise RuntimeError("Claude API anahtarı yok. ~/Library/Application Support/AutoEdit/anthropic_key "
                               "dosyasına yazın, ANTHROPIC_API_KEY ortam değişkenini ayarlayın ya da ayarlarda "
                               "concepts.provider = \"claude_account\" seçin.")
        import anthropic
        client = anthropic.Anthropic(api_key=key)
        msg = client.messages.create(model=model, max_tokens=max_tokens,
                                     messages=[{"role": "user", "content": prompt}])
        return "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
    return _ask_cli(prompt, cfg, model, timeout)


def _ask_cli(prompt, cfg, model, timeout):
    cli = find_claude_cli(cfg)
    if not cli:
        raise RuntimeError("Claude hesabına bağlanmak için 'claude' komutu bulunamadı. Claude masaüstü uygulamasını "
                           "kurun ya da Claude Code'u kurup 'claude' ile hesabınıza giriş yapın "
                           "(ya da config.json'da claude_cli yolunu verin).")
    env = dict(os.environ)
    env.pop(cfg["concepts"].get("api_key_env", "ANTHROPIC_API_KEY"), None)  # hesap girişi kullanılsın
    with tempfile.TemporaryDirectory() as tmp:  # proje dosyaları/CLAUDE.md okunmasın
        proc = subprocess.run([cli, "-p", "--output-format", "json", "--model", model, "--tools", "",
                               "--no-session-persistence"],
                              input=prompt, cwd=tmp, env=env, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout)
    try:
        out = json.loads(proc.stdout)
    except ValueError:
        raise RuntimeError(f"Claude hesabı yanıt vermedi (kod {proc.returncode}):\n"
                           f"{(proc.stderr or proc.stdout)[-800:]}") from None
    if isinstance(out, list):  # bazı sürümler olay listesi döndürür
        out = next((e for e in reversed(out) if e.get("type") == "result"), {})
    if out.get("is_error") or proc.returncode != 0:
        msg = str(out.get("result") or proc.stderr)[-800:]
        if "login" in msg.lower() or "auth" in msg.lower():
            msg += f"\nBir kez giriş yapın: Terminal'de \"{cli}\" komutunu çalıştırıp /login yazın."
        raise RuntimeError("Claude hesabı hatası: " + msg)
    return out.get("result", "")


def ask_json(prompt, cfg, max_tokens=4000, want="array", model=None, section=None):
    """section: modeli hangi ayar bölümünden alacağı (yoksa concepts'teki); bağlantı ayarları her zaman concepts'te."""
    model = model or (cfg.get(section, {}).get("model") if section else None)
    text = ask_text(prompt, cfg, max_tokens=max_tokens, model=model)
    pat = r"\[.*\]" if want == "array" else r"\{.*\}"
    m = re.search(pat, text, re.S)
    if not m:
        raise RuntimeError("Model geçerli JSON döndürmedi:\n" + text[:500])
    return json.loads(m.group(0))


def fmt_ts(sec):
    sec = int(max(0, sec))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def transcript_lines(segments):
    return "\n".join(f"[{s['start']:.1f}s | {fmt_ts(s['start'])}] {s['text']}" for s in segments)
