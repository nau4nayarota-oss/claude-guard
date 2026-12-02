"""Логика Guard на подставном WFP и подставной сети: снимок, закрытие программ при падении VPN."""
import shutil
import subprocess
import time

import pytest

import detect
import guard
from conftest import FakeEngine


@pytest.fixture
def g(tmp_path, monkeypatch):
    monkeypatch.setattr(guard, "CFG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(guard.wfp, "Engine", FakeEngine)
    state = {"vpn": True}

    def fake_net(adapter=""):
        st = detect.NetStatus(route_src="172.19.0.1" if state["vpn"] else "192.168.1.20")
        st.tun_name, st.tun_ips, st.tun_up = "happ-xray", ["172.19.0.1"], state["vpn"]
        return st
    monkeypatch.setattr(detect, "net_status", fake_net)
    gd = guard.Guard()
    gd.cfg.presets = {"claude": False}  # настоящий Claude в тестах не трогаем
    gd.test_state = state
    return gd


def test_snapshot_fields_are_typed(g):
    s = g.tick()
    assert isinstance(s.closed, list) and isinstance(s.attempts, int)
    assert isinstance(s.leaks, dict) and isinstance(s.children_free, list)
    assert isinstance(s.guard_anthropic, bool) and isinstance(s.restart_vpn, bool)


def test_kill_on_drop(g, tmp_path):
    d = tmp_path / "kill"
    d.mkdir()
    exe = d / "kgtestapp.exe"
    shutil.copy(r"C:\Windows\System32\PING.EXE", exe)
    g.cfg.custom_paths, g.cfg.kill_on_drop = [str(d)], True
    p = subprocess.Popen([str(exe), "-t", "127.0.0.1"], stdout=subprocess.DEVNULL, creationflags=0x08000000)
    try:
        assert g.tick().paths == [str(exe)], "под защитой должно быть только тестовое exe"
        g.test_state["vpn"] = False
        g.tick()
        time.sleep(1.2)
        g.tick()
        assert p.poll() is None, "закрыл раньше 3 с"
        time.sleep(2.2)
        s = g.tick()
        time.sleep(0.3)
        assert p.poll() is not None and s.closed == ["kgtestapp.exe"]
    finally:
        if p.poll() is None:
            p.kill()


def test_stop_country_cuts_tun_permit(g):
    applied = []
    g.engine = None
    g._eng().apply = lambda targets, tun, **k: applied.append(list(tun)) or 1
    g.enabled = True
    g.set_stop("ru", True)
    assert g.cfg.stop_country == "RU"
    g.set_view("DE")
    g.tick()
    assert applied[-1] == ["172.19.0.1"] and not g.cfg.force_block
    g.set_view("RU")  # claude.ai увидел реальную страну — TUN больше не разрешён
    s = g.tick()
    assert g.cfg.force_block and s.force_block and applied[-1] == []
    g.set_view("DE")
    g.tick()
    assert not g.cfg.force_block and applied[-1] == ["172.19.0.1"]


def test_filter_delete_wakes_once(g):
    hits = []
    g.on_filters_deleted = lambda: hits.append(1)
    g._watch = {101, 102, 103}
    for fid in (101, 102, 103, 999):
        g._filter_deleted(fid)
    assert hits == [1]
