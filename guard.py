"""Ядро: держит WFP-фильтры в соответствии с найденными exe Claude, адресом TUN и режимом защиты."""
import json
import logging
import os
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
from xml.sax.saxutils import escape

import apps
import detect
import wfp

__version__ = "1.3.7"
APP_DIR = Path(os.environ["APPDATA"]) / "ClaudeGuard"
CFG_PATH = APP_DIR / "config.json"
TASK_NAME = "ClaudeGuard"
MODE_CLAUDE, MODE_SYSTEM = "claude", "system"
log = logging.getLogger("guard")


class State(Enum):
    ONLINE = "online"    # защита включена, трафик идёт через VPN
    BLOCKED = "blocked"  # защита включена, VPN нет — Claude отрезан
    OFF = "off"          # защита выключена, но сейчас всё через VPN
    LEAK = "leak"        # защита выключена и VPN нет — светится реальный IP


@dataclass
class Snapshot:
    state: State
    enabled: bool
    net: detect.NetStatus
    paths: list[str]
    running: set[str]
    error: str | None = None
    warning: str | None = None
    mode: str = MODE_CLAUDE
    system_active: bool = False
    allow_lan: bool = True
    custom_paths: list[str] = field(default_factory=list)
    vpn_apps: list[str] = field(default_factory=list)
    versions: dict = field(default_factory=dict)
    versions_updated: str = ""
    filters: int = 0
    # (id, имя, exe) по программам под защитой — для плашек на главной
    groups: list = field(default_factory=list)
    # состояние пресетов для страницы «Программы»: id, name, enabled, found, running
    presets: list = field(default_factory=list)
    tun_adapter: str = ""  # выбранный вручную VPN-адаптер, пусто — авто


@dataclass
class Config:
    # Последний известный адрес TUN: нужен, чтобы при выключенном VPN и после ребута
    # фильтры продолжали пускать трафик только с этого адреса
    tun_ips: list[str] = field(default_factory=list)
    # exe claude, замеченные среди процессов вне стандартных мест установки
    extra_paths: list[str] = field(default_factory=list)
    # свои программы: папки/exe, добавленные вручную или из поиска
    custom_paths: list[str] = field(default_factory=list)
    # пресеты программ (Claude, Codex, браузеры...): id -> включён
    presets: dict = field(default_factory=lambda: {"claude": True})
    # exe, найденные пресетами раньше: MSIX-приложения видно только пока они запущены, а защищать их надо всегда
    preset_paths: dict = field(default_factory=dict)
    mode: str = MODE_CLAUDE
    allow_lan: bool = True
    # exe VPN-клиента, которым в режиме «весь ПК» нужен прямой выход к серверу.
    # Храним, чтобы после ребута фильтры пускали клиент ещё до запуска этой программы
    vpn_apps: list[str] = field(default_factory=list)
    versions: dict = field(default_factory=dict)
    versions_updated: str = ""
    # VPN-адаптер, выбранный вручную в настройках; пусто — ищем сами по имени и описанию
    tun_adapter: str = ""
    # намерение пользователя: если фильтры кто-то снял, при включённой защите их надо вернуть.
    # None — старый конфиг без поля, берём фактическое состояние WFP
    enabled: bool | None = None

    @classmethod
    def load(cls) -> "Config":
        try:
            d = json.loads(CFG_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls()
        known = cls.__dataclass_fields__
        return cls(**{k: v for k, v in d.items() if k in known})

    def save(self) -> None:
        APP_DIR.mkdir(parents=True, exist_ok=True)
        CFG_PATH.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=2), encoding="utf-8")


class Guard:
    def __init__(self):
        self.cfg = Config.load()
        self.engine: wfp.Engine | None = None
        has_filters = bool(self._eng().our_filters())
        if self.cfg.enabled is None:
            self.cfg.enabled = has_filters
            self.cfg.save()
        self.enabled = bool(self.cfg.enabled)
        self.paths: dict[str, str] = {}
        self._applied: tuple | None = None
        self._via_vpn: bool | None = None
        self._filters = 0
        self._ticks = 0
        self._groups: list = []
        self._statuses: list = []
        self._system_active = False
        self.error: str | None = None
        self.warning: str | None = None
        log.info("Старт. Защита %s", "включена" if self.enabled else "выключена")
        if self.enabled and not has_filters:
            log.warning("Фильтры WFP отсутствовали при запуске — восстанавливаю")

    def _eng(self) -> wfp.Engine:
        if self.engine is None:
            self.engine = wfp.Engine()
        return self.engine

    def _reset_engine(self) -> None:
        if self.engine:
            self.engine.close()
        self.engine = None

    def _wfp_call(self, fn) -> None:
        try:
            fn()
            self.error = None
        except (OSError, wfp.WfpError) as e:
            if self.error != str(e):
                log.error("Ошибка WFP: %s", e)
            self.error = str(e)
            self._applied = None
            self._reset_engine()

    # --- управление из интерфейса (вызывается в потоке воркера) ---

    def set_enabled(self, on: bool) -> None:
        def go():
            if on:
                self.enabled = True
                self._applied = None
                self._sync()
                log.info("Защита включена")
            else:
                n = self._eng().remove_all()
                self.enabled = False
                self._applied = None
                self._filters = 0
                log.info("Защита выключена, удалено фильтров: %d", n)
            self.cfg.enabled = self.enabled
            self.cfg.save()
        self._wfp_call(go)

    def set_mode(self, mode: str) -> None:
        if mode == self.cfg.mode:
            return
        self.cfg.mode = mode
        self.cfg.save()
        log.info("Режим защиты: %s", "весь компьютер" if mode == MODE_SYSTEM else "только выбранные программы")

    def set_allow_lan(self, on: bool) -> None:
        self.cfg.allow_lan = on
        self.cfg.save()
        log.info("Локальная сеть в режиме «весь ПК»: %s", "разрешена" if on else "закрыта")

    def edit_list(self, which: str, path: str, add: bool) -> None:
        lst: list[str] = getattr(self.cfg, which)
        norm = os.path.normcase(os.path.abspath(path))
        lst[:] = [p for p in lst if os.path.normcase(os.path.abspath(p)) != norm]
        if add:
            lst.append(path)
        self.cfg.save()
        what = "Своя программа" if which == "custom_paths" else "VPN-клиент"
        log.info("%s %s: %s", what, "добавлена" if add else "удалена", path)

    def set_tun_adapter(self, name: str) -> None:
        if name == self.cfg.tun_adapter:
            return
        self.cfg.tun_adapter = name
        self.cfg.save()
        log.info("VPN-адаптер: %s", name or "автоматически")

    def set_preset(self, pid: str, on: bool) -> None:
        self.cfg.presets[pid] = on
        self.cfg.save()
        name = apps.PRESET_BY_ID[pid].name if pid in apps.PRESET_BY_ID else pid
        log.info("Пресет %s: %s", name, "под защитой" if on else "снят с защиты")

    def drop_all_filters(self) -> None:
        def go():
            n = self._eng().remove_all()
            self.enabled = False
            self._applied = None
            self._filters = 0
            self.cfg.enabled = False
            self.cfg.save()
            log.info("Все фильтры сняты вручную: %d", n)
        self._wfp_call(go)

    # --- синхронизация ---

    def _sync(self) -> None:
        vpn_apps = sorted({p for p in self.cfg.vpn_apps if os.path.isfile(p)})
        system = self.cfg.mode == MODE_SYSTEM
        self.warning = None
        if system and not vpn_apps:
            # без разрешённого VPN-клиента «весь ПК» отрежет и сам VPN — остаёмся на «только выбранные программы»
            self.warning = "no_vpn_client"
            system = False
        key = (tuple(sorted(self.paths)), tuple(self.cfg.tun_ips), system, self.cfg.allow_lan, tuple(vpn_apps))
        if key == self._applied:
            return
        targets = [wfp.Target(p) for p in self.paths.values()]
        n = self._eng().apply(targets, self.cfg.tun_ips, system=system,
                              allow_apps=[wfp.Target(p) for p in vpn_apps], allow_lan=self.cfg.allow_lan)
        self._applied = key
        self._filters = n
        self._system_active = system
        log.info("Фильтры обновлены: %d шт., режим: %s, exe под защитой: %d, TUN: %s", n,
                 "весь ПК" if system else "выбранные программы", len(targets), ", ".join(self.cfg.tun_ips) or "нет")

    def _verify_and_sync(self) -> None:
        # раз в 5 с сверяемся с WFP: фильтры могли снять снаружи (другая программа, сброс WFP),
        # а без проверки окно продолжало бы показывать «защищено»
        if self._applied is not None and self._ticks % 5 == 0:
            n = len(self._eng().our_filters())
            if n != self._filters:
                log.warning("Фильтры WFP пропали (%d из %d) — восстанавливаю", n, self._filters)
                self._applied = None
        self._sync()

    def _track_versions(self, paths) -> None:
        v = detect.claude_versions(paths)
        old = self.cfg.versions or {}
        changed = False
        for k, name in (("desktop", "Claude Desktop"), ("code", "Claude Code")):
            if v.get(k) and v[k] != old.get(k):
                if old.get(k):
                    log.info("Обновление %s: %s → %s", name, old[k], v[k])
                    self.cfg.versions_updated = time.strftime("%Y-%m-%d %H:%M")
                changed = True
        if changed:
            self.cfg.versions = {**old, **{k: x for k, x in v.items() if x}}
            self.cfg.save()

    def tick(self) -> Snapshot:
        net = detect.net_status(self.cfg.tun_adapter)
        # переходы пишем в журнал, чтобы по нему было видно, падал ли VPN на самом деле
        if self._via_vpn is not None and net.via_vpn != self._via_vpn:
            if net.via_vpn:
                log.info("VPN вернулся: маршрут через %s", net.route_src)
            else:
                log.warning("VPN упал: маршрут %s", f"напрямую через {net.route_src}" if net.route_src else "отсутствует")
        self._via_vpn = net.via_vpn
        if net.tun_ips and net.tun_ips != self.cfg.tun_ips:
            log.info("Адрес TUN %s: %s", net.tun_name, ", ".join(net.tun_ips))
            self.cfg.tun_ips = net.tun_ips
            self.cfg.save()

        installed = detect.dedup(detect.installed_claude())
        # один проход по процессам: VPN-клиент, пресеты, claude вне стандартных мест, индикатор «запущено»
        names = (detect.VPN_PROCS | apps.preset_proc_names() | {"claude.exe"}
                 | {os.path.basename(p).lower() for p in (*installed.values(), *self.paths.values())})
        procs = detect.proc_scan(names)

        vpn_now = detect.dedup(detect.vpn_client_exes(procs))
        known = detect.dedup(self.cfg.vpn_apps)
        new = [p for k, p in vpn_now.items() if k not in known]
        if new:
            self.cfg.vpn_apps = sorted(known.values()) + sorted(new)
            self.cfg.save()
            log.info("VPN-клиент: %s", ", ".join(sorted({os.path.basename(p) for p in new})))
        vpn_set = set(detect.dedup(self.cfg.vpn_apps))

        extra = detect.dedup(p for p in self.cfg.extra_paths if os.path.isfile(p))
        custom = {k: detect.dedup(detect.exes_in(p)) for k, p in detect.dedup(self.cfg.custom_paths).items()}
        custom_all = {k for d in custom.values() for k in d}
        for p in procs.get("claude.exe", ()):
            k = os.path.normcase(os.path.abspath(p))
            if k not in installed and k not in extra and k not in custom_all:
                extra[k] = p
                log.info("Найден claude.exe вне стандартных мест: %s", p)
        if sorted(extra.values()) != sorted(self.cfg.extra_paths):
            self.cfg.extra_paths = sorted(extra.values())
            self.cfg.save()

        running = {os.path.normcase(os.path.abspath(p)) for s in procs.values() for p in s}
        groups, statuses, changed = [], [], False
        for pr in apps.PRESETS:
            if pr.id == "claude":
                found = {**installed, **extra}
            else:
                found = detect.dedup([*apps.find(pr, procs),
                                      *(p for p in self.cfg.preset_paths.get(pr.id, []) if os.path.isfile(p))])
                if sorted(found.values()) != sorted(self.cfg.preset_paths.get(pr.id, [])):
                    self.cfg.preset_paths[pr.id] = sorted(found.values())
                    changed = True
            found = {k: v for k, v in found.items() if apps.protectable(v, vpn_set)}
            on = bool(self.cfg.presets.get(pr.id, False))
            statuses.append({"id": pr.id, "name": pr.name, "enabled": on, "found": len(found),
                             "running": sum(1 for k in found if k in running)})
            if on and found:
                groups.append((pr.id, pr.name, found))
        for key, exes in custom.items():
            exes = {k: v for k, v in exes.items() if apps.protectable(v, vpn_set)}
            if exes:
                src = self.cfg.custom_paths[[os.path.normcase(os.path.abspath(p)) for p in self.cfg.custom_paths].index(key)]
                groups.append(("custom", Path(src).stem or src, exes))
        if changed:
            self.cfg.save()

        paths = {k: v for _, _, g in groups for k, v in g.items() if os.path.isfile(v)}
        if not self.paths and paths:
            log.info("Под защитой exe: %d (%s)", len(paths), ", ".join(n for _, n, _ in groups))
        else:
            for k in paths.keys() - self.paths.keys():
                log.info("Новый exe под защитой: %s", paths[k])
        for k in self.paths.keys() - paths.keys():
            log.info("Пропал: %s", self.paths[k])
        self.paths = paths
        self._groups = [(gid, name, sorted(g.values())) for gid, name, g in groups]
        self._statuses = statuses
        self._track_versions(installed.values())

        self._ticks += 1
        if self.enabled:
            self._wfp_call(self._verify_and_sync)

        if self.enabled:
            state = State.ONLINE if net.via_vpn else State.BLOCKED
        else:
            state = State.OFF if net.via_vpn else State.LEAK
        return Snapshot(state, self.enabled, net, sorted(paths.values()), {k for k in running if k in paths},
                        self.error, self.warning if self.enabled else None, self.cfg.mode,
                        self._system_active and self.enabled, self.cfg.allow_lan, list(self.cfg.custom_paths),
                        list(self.cfg.vpn_apps), dict(self.cfg.versions), self.cfg.versions_updated,
                        self._filters if self.enabled else 0, list(self._groups), list(self._statuses),
                        self.cfg.tun_adapter)


# --- автозапуск через планировщик: обычный Run-ключ не умеет стартовать с правами админа без UAC ---

def _launch_cmd() -> tuple[str, str, str]:
    if getattr(sys, "frozen", False):
        return sys.executable, "--tray", str(Path(sys.executable).parent)
    exe = Path(sys.executable)
    pyw = exe.with_name("pythonw.exe")
    main = Path(__file__).with_name("main.py")
    return str(pyw if pyw.exists() else exe), f'"{main}" --tray', str(main.parent)


def _schtasks(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["schtasks", *args], capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)


def autostart_enabled() -> bool:
    return _schtasks("/Query", "/TN", TASK_NAME).returncode == 0


def set_autostart(on: bool) -> None:
    if not on:
        _schtasks("/Delete", "/TN", TASK_NAME, "/F")
        log.info("Автозапуск выключен")
        return
    cmd, args, cwd = _launch_cmd()
    user = f"{os.environ.get('USERDOMAIN', '')}\\{os.environ['USERNAME']}"
    # через XML, потому что у /Create по умолчанию лимит работы 72 ч и запрет старта от батареи
    xml = f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <Triggers><LogonTrigger><Enabled>true</Enabled><UserId>{escape(user)}</UserId></LogonTrigger></Triggers>
  <Principals><Principal id="Author"><UserId>{escape(user)}</UserId><LogonType>InteractiveToken</LogonType><RunLevel>HighestAvailable</RunLevel></Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author"><Exec><Command>{escape(cmd)}</Command><Arguments>{escape(args)}</Arguments><WorkingDirectory>{escape(cwd)}</WorkingDirectory></Exec></Actions>
</Task>"""
    with tempfile.NamedTemporaryFile("w", suffix=".xml", delete=False, encoding="utf-16") as f:
        f.write(xml)
    try:
        r = _schtasks("/Create", "/TN", TASK_NAME, "/XML", f.name, "/F")
    finally:
        os.unlink(f.name)
    if r.returncode:
        raise OSError(r.stderr.decode("cp866", "replace").strip() or "schtasks /Create failed")
    log.info("Автозапуск включён")
