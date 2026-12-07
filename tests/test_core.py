"""Без Qt и без сети: подпись, атомарная запись, установка, запросы только через VPN, сетевые адаптеры."""
import hashlib
import json
import sys
import time

import pytest

import detect
import guard
import installer
import netio
import updates
import wfp


def _sign(key, digest: bytes) -> bytes:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec, utils
    r, s = utils.decode_dss_signature(key.sign(digest, ec.ECDSA(utils.Prehashed(hashes.SHA256()))))
    return r.to_bytes(32, "big") + s.to_bytes(32, "big")


def test_signature_roundtrip():
    from cryptography.hazmat.primitives.asymmetric import ec
    key = ec.generate_private_key(ec.SECP256R1())
    n = key.public_key().public_numbers()
    pub = n.x.to_bytes(32, "big") + n.y.to_bytes(32, "big")
    d = hashlib.sha256(b"ClaudeGuard.exe").digest()
    sig = _sign(key, d)
    assert updates.verify_sig(d, sig, pub)
    assert not updates.verify_sig(hashlib.sha256(b"other").digest(), sig, pub)
    assert not updates.verify_sig(d, sig[:-1] + bytes([sig[-1] ^ 1]), pub)
    assert not updates.verify_sig(d, sig, updates.RELEASE_PUBKEY)  # подпись чужим ключом под нашим не проходит


def test_atomic_write(tmp_path):
    p = tmp_path / "config.json"
    guard.atomic_write(p, json.dumps({"enabled": True}))
    assert json.loads(p.read_text(encoding="utf-8")) == {"enabled": True}
    assert not (tmp_path / "config.json.tmp").exists()


def test_install_location_checks(monkeypatch):
    assert installer.is_protected(installer.EXE)
    assert not installer.is_protected(r"D:\Downloads\ClaudeGuard.exe")
    assert not installer.is_protected(str(installer.INSTALL_DIR) + r"Evil\x.exe")  # префикс-подделка
    monkeypatch.setattr(installer, "frozen", lambda: True)
    with pytest.raises(guard.UnsafeAutostart):
        guard.set_autostart(True, exe=installer.INSTALL_DIR.parent / "Elsewhere" / "ClaudeGuard.exe")


def test_requests_only_via_vpn():
    netio.set_source(None)
    with pytest.raises(netio.NoVpn):
        netio.claude_view()
    assert "VPN" in updates.check().error
    netio.set_source("192.0.2.1")  # чужой адрес: запрос должен упасть, а не уйти мимо VPN
    with pytest.raises(OSError):
        netio.claude_view(timeout=5)
    netio.set_source(None)


def test_adapters_and_process_tree_fast():
    ads = detect._adapters()
    assert any(a.loopback for a in ads)
    assert all(not ip.startswith(("fe80", "169.254.")) for a in ads for ip in a.ips)
    t = time.perf_counter()
    detect.descendants([sys.executable])
    assert time.perf_counter() - t < 1.0  # вариант на psutil занимал 3 с и держал GIL


def test_descendants_ignore_reused_pid(monkeypatch):
    # wininit.exe — сирота с ppid умершего smss.exe; этот pid достался claude.exe
    table = [(100, 4, "claude.exe"), (200, 100, "node.exe"), (300, 100, "wininit.exe"), (400, 300, "avp.exe")]
    exes = {100: r"C:\c\claude.exe", 200: r"C:\n\node.exe", 300: r"C:\Windows\System32\wininit.exe",
            400: r"C:\k\avp.exe"}
    born = {100: 1000, 200: 2000, 300: 10, 400: 20}
    monkeypatch.setattr(detect, "_proc_table", lambda: table)
    monkeypatch.setattr(detect, "_exe_of", exes.get)
    monkeypatch.setattr(detect, "_created", born.get)
    assert detect.descendants([r"C:\c\claude.exe"]) == [r"C:\n\node.exe"]


def test_app_id_fallback_matches_api(monkeypatch):
    t = wfp.Target(sys.executable)
    api = wfp.target_blob(t)
    assert api == (wfp.nt_path(sys.executable) + "\0").encode("utf-16-le")

    def denied(path):  # так отвечает самозащита Kaspersky на avp.exe
        raise wfp.WfpError(f"FwpmGetAppIdFromFileName0({path}): 0x00000005")
    monkeypatch.setattr(wfp, "app_id_from_file", denied)
    assert wfp.target_blob(t) == api


def test_vpn_detection_rules():
    wg = detect.Adapter("Дом", "WireGuard Tunnel", 2, True, ["10.8.0.2"], False, False)
    ts = detect.Adapter("Tailscale", "Tailscale Tunnel", 3, True, ["100.64.0.5"], False, False)
    nic = detect.Adapter("Ethernet 2", "Realtek Gaming 2.5GbE", 1, True, ["192.168.1.20"], False, True)
    assert wg.vpn_like
    assert not ts.vpn_like
    assert not nic.vpn_like
