"""Claude sohbeti (autoedit/chat.py): sahte `claude` komutuyla akış, oturum devamı, durdurma ve geçmiş.

Çalıştırma:  python3 tests/test_chat.py <çalışma_klasörü>
"""
import json
import os
import shutil
import stat
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from autoedit import chat, config  # noqa: E402

FAKE = os.path.join(HERE, "fake_claude.py")


def calls(log):
    with open(log, encoding="utf-8") as f:
        return [json.loads(ln) for ln in f]


def main(work):
    root = os.path.join(work, "chat")
    shutil.rmtree(root, ignore_errors=True)
    os.makedirs(os.path.join(root, "_AutoEdit"))
    os.chmod(FAKE, os.stat(FAKE).st_mode | stat.S_IXUSR)
    log = os.path.join(work, "fake_claude.log")
    if os.path.exists(log):
        os.remove(log)
    os.environ["FAKE_CLAUDE_LOG"] = log
    cfg = config.load()
    cfg["claude_cli"] = FAKE
    events = []
    on = lambda k, t: events.append((k, t))  # noqa: E731

    sysp = chat.system_prompt(root, chat.project_context(None, root, {}), False, False)
    assert root in sysp and "Yalnızca dosya okuyabilirsin" in sysp
    assert "Komut çalıştırabilir" in chat.system_prompt(root, chat.project_context(None, root, {}), True, True)

    # ilk mesaj: salt okuma araçları, yeni oturum
    r = chat.Chat(cfg, root, on).run("merhaba", None, sysp, False)
    assert not r["error"] and r["text"] == "Tamam: merhaba" and r["session_id"] == "sess-1", r
    assert ("tool", "Read: _AutoEdit/state.json") in events and ("text", "Tamam: merhaba") in events, events
    c = calls(log)[-1]
    assert c["cwd"] == os.path.realpath(root) or c["cwd"] == root, c["cwd"]
    a = c["args"]
    assert a[a.index("--tools") + 1] == "Read,Glob,Grep" and "--resume" not in a and "--permission-mode" not in a
    assert a[a.index("--append-system-prompt") + 1] == sysp

    # ikinci mesaj: oturum devam eder, değişiklik izniyle yazma araçları
    r = chat.Chat(cfg, root, on).run("kopyala", "sess-1", sysp, True)
    a = calls(log)[-1]["args"]
    assert a[a.index("--resume") + 1] == "sess-1" and "Bash" in a[a.index("--tools") + 1], a
    assert a[a.index("--permission-mode") + 1] == "acceptEdits"

    # kayıtlı oturum bu bilgisayarda yoksa yeni oturumla bir kez yeniden dener
    events.clear()
    r = chat.Chat(cfg, root, on).run("devam", "kayip", sysp, False)
    assert not r["error"] and r["session_id"] == "sess-1", r
    assert any(k == "info" and "bulunamadı" in t for k, t in events), events

    # giriş hatası: kullanıcıya /login yolu gösterilir
    r = chat.Chat(cfg, root, on).run("giriş", None, sysp, False)
    assert r["error"] and "/login" in r["text"], r

    # durdurma: uzun iş anında kesilir
    obj = chat.Chat(cfg, root, on)
    out = {}
    th = threading.Thread(target=lambda: out.update(obj.run("uzun iş", None, sysp, False)))
    t0 = time.time()
    th.start()
    time.sleep(1.0)
    obj.stop()
    th.join(10)
    assert not th.is_alive() and out["text"] == "Durduruldu." and time.time() - t0 < 8, out

    # komut bulunamazsa açık hata
    cfg2 = dict(cfg, claude_cli="/yok/claude")
    orig = chat.find_cli
    chat.find_cli = lambda c: None
    r = chat.Chat(cfg2, root, on).run("x", None, sysp, False)
    chat.find_cli = orig
    assert r["error"] and "bulunamadı" in r["text"]

    # geçmiş: kaydet / yükle / yeni sohbet (eskisi saklanır)
    h = {"session_id": "sess-1", "messages": [{"role": "user", "text": "merhaba", "t": "x"}]}
    chat.save_history(root, h)
    assert chat.load_history(root) == h
    chat.reset_history(root)
    assert chat.load_history(root) == {"session_id": None, "messages": []}
    assert any(f.endswith(".eski.json") for f in os.listdir(os.path.join(root, "_AutoEdit")))
    print("SOHBET TESTİ BAŞARILI")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "/tmp/autoedit_test")
