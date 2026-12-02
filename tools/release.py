"""Релиз одной командой: тесты → сборка → SHA-256 → подпись → публикация на GitHub → проверка.

    .venv\\Scripts\\python.exe tools\\release.py --notes notes.md --title "Claude Guard 1.5.0 — …"

В заметках {SHA256} заменяется на отпечаток exe. Закрытый ключ подписи — %USERPROFILE%\\.claude-guard\\release_key.pem
(вне репозитория; потеряешь — обновления из программы перестанут ставиться, держи копию).
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import guard  # noqa: E402
import updates  # noqa: E402

KEY = Path.home() / ".claude-guard" / "release_key.pem"
REPO = updates.REPO


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k != "GITHUB_TOKEN"}  # в окружении лежит протухший токен
    # gh и git отдают UTF-8 (в заметках кириллица) — в кодировке консоли cp1251 разбор падал
    return subprocess.run(cmd, cwd=ROOT, env=env, text=True, encoding="utf-8", errors="replace",
                          capture_output=True, **kw)


def die(msg: str) -> None:
    print(f"СТОП: {msg}")
    sys.exit(1)


def sign(digest: bytes) -> bytes:
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec, utils
    key = serialization.load_pem_private_key(KEY.read_bytes(), None)
    r, s = utils.decode_dss_signature(key.sign(digest, ec.ECDSA(utils.Prehashed(hashes.SHA256()))))
    return r.to_bytes(32, "big") + s.to_bytes(32, "big")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--notes", required=True, help="markdown с заметками; {SHA256} подставится")
    ap.add_argument("--title", required=True)
    a = ap.parse_args()
    ver = guard.__version__
    tag = f"v{ver}"

    if run(["git", "status", "--porcelain"]).stdout.strip():
        die("есть незакоммиченные изменения")
    run(["git", "fetch", "-q"])
    if run(["git", "rev-parse", "HEAD"]).stdout != run(["git", "rev-parse", "@{u}"]).stdout:
        die("HEAD не совпадает с origin — сначала push")
    if f"'{ver}'" not in (ROOT / "version_info.txt").read_text(encoding="utf-8"):
        die(f"version_info.txt не на версии {ver}")
    if run(["gh", "release", "view", tag, "--repo", REPO]).returncode == 0:
        die(f"релиз {tag} уже есть")
    if not KEY.exists():
        die(f"нет ключа подписи {KEY}")

    print("тесты…")
    t = run([sys.executable, "-m", "pytest", "-q", "tests"])
    if t.returncode:
        print(t.stdout[-3000:])
        die("тесты упали")

    print("сборка…")
    out = ROOT / "release" / tag
    b = run([str(ROOT / ".venv" / "Scripts" / "pyinstaller.exe"), "--noconfirm", "--clean",
             "--distpath", str(out), "--workpath", str(ROOT / "release" / "build"), "ClaudeGuard.spec"])
    exe = out / "ClaudeGuard.exe"
    if b.returncode or not exe.exists():
        print(b.stderr[-3000:])
        die("сборка не удалась")
    if updates.file_version(exe) != ver:
        die(f"версия в exe {updates.file_version(exe)} ≠ {ver}")

    digest = hashlib.sha256(exe.read_bytes()).digest()
    sig = sign(digest)
    if not updates.verify_sig(digest, sig):
        die("подпись не прошла проверку открытым ключом из программы")
    sig_path = exe.with_name(exe.name + updates.SIG_SUFFIX)
    sig_path.write_bytes(sig)
    sha = digest.hex()
    print("SHA-256:", sha)

    notes = Path(a.notes).read_text(encoding="utf-8").replace("{SHA256}", sha)
    notes_out = out / "notes.md"
    notes_out.write_text(notes, encoding="utf-8")
    p = run(["gh", "release", "create", tag, str(exe), str(sig_path), "--repo", REPO, "--target", "main",
             "--title", a.title, "--notes-file", str(notes_out)])
    if p.returncode:
        die(f"gh release create: {p.stderr.strip()}")
    print(p.stdout.strip())

    rel = json.loads(run(["gh", "api", f"repos/{REPO}/releases/tags/{tag}"]).stdout)
    names = {x["name"]: x for x in rel.get("assets", [])}
    got = (names.get("ClaudeGuard.exe") or {}).get("digest", "")
    if got != f"sha256:{sha}" or "ClaudeGuard.exe.sig" not in names:
        die(f"на GitHub не то: digest={got}, ассеты={list(names)}")
    print("OK: digest совпал, подпись загружена")


if __name__ == "__main__":
    main()
