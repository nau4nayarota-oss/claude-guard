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

__version__ = "1.5.2"
APP_DIR = Path(os.environ["APPDATA"]) / "ClaudeGuard"
CFG_PATH = APP_DIR / "config.json"
TASK_NAME = "ClaudeGuard"
MODE_CLAUDE, MODE_SYSTEM = "claude", "system"
KILL_DELAY_S = 3.0  # короткий обрыв при переподключении VPN — не повод закрывать программы
RESTART_DELAY_S = 30.0  # столько ждём, что VPN-клиент переподключится сам, прежде чем перезапустить его
# мгновенная подписка WFP на удаление фильтров (проверена с правами админа: удаление из чужой сессии приходит за ~1 мс);
# сверка раз в секунду остаётся страховкой, если подписка недоступна
SUBSCRIBE_CHANGES = True
log = logging.getLogger("guard")


def atomic_write(path: Path, text: str) -> None:
    """Пишем во временный файл рядом и подменяем одним действием: оборвавшаяся запись
    (сбой питания, падение) не оставит полупустой config.json, из-за которого сбросятся все настройки."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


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
    kill_on_drop: bool = False
    closed: list = field(default_factory=list)  # имена exe, закрытых на этом тике из-за падения VPN
    attempts: int = 0  # соединений, отброшенных нашими фильтрами с прошлого тика
    protect_children: bool = False
    children_free: list = field(default_factory=list)  # exe дочерних процессов без защиты
    leaks: dict = field(default_factory=dict)  # detect.leak_report()
    restart_vpn: bool = False
    guard_anthropic: bool = True
    stop_country: str = ""
    stop_block: bool = False
    force_block: bool = False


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
    # закрывать программы под защитой, если VPN не вернулся за KILL_DELAY_S
    kill_on_drop: bool = False
    # к адресам Anthropic — только через VPN для всех программ, включая сам VPN-клиент
    guard_anthropic: bool = True
    # брать под защиту exe, которые запускают программы под защитой (MCP-серверы, node, python, git)
    protect_children: bool = False
    child_paths: list[str] = field(default_factory=list)
    child_paths_v: int = 0
    # перезапускать окно VPN-клиента, если VPN не вернулся за RESTART_DELAY_S
    restart_vpn: bool = False
    # страна, которую claude.ai видеть не должен (обычно своя реальная), и блокировать ли тогда Claude
    stop_country: str = ""
    stop_block: bool = False
    force_block: bool = False  # сейчас claude.ai видит стоп-страну: держим программы без сети и через VPN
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
        atomic_write(CFG_PATH, json.dumps(asdict(self), ensure_ascii=False, indent=2))


class Guard:
    def __init__(self):
        self.fresh = not CFG_PATH.exists()  # первый запуск на этом ПК — покажем мастер
        self.cfg = Config.load()
        self.engine: wfp.Engine | None = None
        has_filters = bool(self._eng().our_filters())
        if self.cfg.enabled is None:
            self.cfg.enabled = has_filters
            self.cfg.save()
        self.enabled = bool(self.cfg.enabled)
        if self.cfg.child_paths_v < 1:
            # до 1.5.2 переиспользованный pid делал «дочерними» службы и антивирус — собираем список заново,
            # настоящие потомки вернутся за 5 с, как только запустятся
            if self.cfg.child_paths:
                log.info("Список дочерних процессов сброшен: %d exe", len(self.cfg.child_paths))
            self.cfg.child_paths, self.cfg.child_paths_v = [], 1
            self.cfg.save()
        self.paths: dict[str, str] = {}
        self._applied: tuple | None = None
        self._via_vpn: bool | None = None
        self._down_since: float | None = None  # когда упал VPN, который до этого был
        self._ours: dict[int, str] = {}  # id наших фильтров -> имя: по ним узнаём свои отбросы в журнале WFP
        self._ne_since = wfp.filetime_now()
        self._ne_ok: bool | None = None
        self._children_free: list[str] = []
        self._watch: set[int] = set()  # id наших фильтров, об удалении которых WFP сообщит сам
        self.on_filters_deleted = None  # вызывается из потока RPC — интерфейс подставляет передачу сигнала
        self._drop_at: float | None = None  # момент падения — для перезапуска клиента (_down_since сбрасывает закрытие)
        self._restarted = False
        self._leaks: dict = {}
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
            if SUBSCRIBE_CHANGES and hasattr(self.engine, "subscribe_deletes"):
                try:
                    self.engine.subscribe_deletes(self._filter_deleted)
                except (OSError, wfp.WfpError) as e:  # без подписки остаётся сверка раз в секунду
                    log.warning("Подписка на изменения WFP недоступна: %s", e)
        return self.engine

    def _filter_deleted(self, fid: int) -> None:
        if fid in self._watch:
            self._watch = set()  # сняли сразу все — будим один раз, а не на каждый из десятков фильтров
            cb = self.on_filters_deleted
            if cb:
                cb()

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

    def set_stop(self, country: str, block: bool) -> None:
        country = country.strip().upper()[:2]
        if (country, block) != (self.cfg.stop_country, self.cfg.stop_block):
            self.cfg.stop_country, self.cfg.stop_block = country, block
            if not (country and block):
                self.cfg.force_block = False
            self.cfg.save()
            log.info("Стоп-страна: %s, блокировать Claude: %s", country or "нет", "да" if block else "нет")

    def set_view(self, loc: str) -> None:
        """Результат «что видит Claude»: страна совпала со стоп-страной — блок, иначе — снимаем блок."""
        hit = bool(self.cfg.stop_country) and loc.upper() == self.cfg.stop_country
        want = hit and self.cfg.stop_block
        if want != self.cfg.force_block:
            self.cfg.force_block = want
            self.cfg.save()
            if want:
                log.warning("Стоп-страна: claude.ai видит %s — программы под защитой отрезаны и через VPN", loc)
            else:
                log.info("Стоп-страна: claude.ai видит %s — блок снят", loc)

    def set_restart_vpn(self, on: bool) -> None:
        self.cfg.restart_vpn = on
        self.cfg.save()
        log.info("Перезапуск VPN-клиента при падении: %s", "включён" if on else "выключен")

    def set_protect_children(self, on: bool) -> None:
        self.cfg.protect_children = on
        self.cfg.save()
        self._ticks = 0  # пересканировать детей на этом же тике
        log.info("Дочерние процессы под защитой: %s", "включено" if on else "выключено")

    def set_smhnr(self, disable: bool) -> None:
        detect.set_smhnr_disabled(disable)
        # политика DNS-клиента подхватывается при обновлении групповой политики
        subprocess.Popen(["gpupdate", "/target:computer"], creationflags=subprocess.CREATE_NO_WINDOW)
        self._leaks = detect.leak_report()
        log.info("Параллельные DNS-запросы во все адаптеры: %s", "выключены" if disable else "по умолчанию Windows")

    def set_guard_anthropic(self, on: bool) -> None:
        self.cfg.guard_anthropic = on
        self.cfg.save()
        log.info("Адреса Anthropic только через VPN: %s", "включено" if on else "выключено")

    def set_kill_on_drop(self, on: bool) -> None:
        self.cfg.kill_on_drop = on
        self.cfg.save()
        log.info("Закрытие программ при падении VPN: %s", "включено" if on else "выключено")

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

    def uninstall(self) -> int:
        """Защита выключается насовсем: иначе проверка целостности вернула бы фильтры."""
        self.enabled = False
        self._applied = None
        self._filters = 0
        self.cfg.enabled = False
        n = uninstall(self._eng())
        self._reset_engine()
        return n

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
        key = (tuple(sorted(self.paths)), tuple(self.cfg.tun_ips), system, self.cfg.allow_lan, tuple(vpn_apps),
               self.cfg.guard_anthropic)
        key += (self.cfg.force_block,)
        if key == self._applied:
            return
        targets = [wfp.Target(p) for p in self.paths.values()]
        self._watch = set()  # свои удаления при перестройке — не тревога
        # стоп-страна: убираем разрешение для TUN — программы под защитой без сети и через VPN
        tun = [] if self.cfg.force_block else self.cfg.tun_ips
        n = self._eng().apply(targets, tun, system=system,
                              allow_apps=[wfp.Target(p) for p in vpn_apps], allow_lan=self.cfg.allow_lan,
                              anthropic=self.cfg.guard_anthropic)
        self._applied = key
        self._filters = n
        self._system_active = system
        self._ours = dict(self._eng().our_filters())
        self._watch = set(self._ours)
        log.info("Фильтры обновлены: %d шт., режим: %s, exe под защитой: %d, TUN: %s", n,
                 "весь ПК" if system else "выбранные программы", len(targets), ", ".join(self.cfg.tun_ips) or "нет")

    def _verify_and_sync(self) -> None:
        # каждую секунду сверяемся с WFP: фильтры могли снять снаружи (другая программа, сброс WFP).
        # Раньше раз в 5 с — это до 5 с без защиты, если снять их, пока VPN лежит
        if self._applied is not None:
            ours = self._eng().our_filters()
            self._ours = dict(ours)
            n = len(ours)
            if n != self._filters:
                log.warning("Фильтры WFP пропали (%d из %d) — восстанавливаю", n, self._filters)
                self._applied = None
        self._sync()

    def _collect_drops(self) -> int:
        """Раз в 5 с: что наши фильтры отбросили — в журнал одной строкой по программам."""
        if not self._ours or self._ticks % 5:
            return 0
        eng = self._eng()
        if self._ne_ok is None:
            self._ne_ok = eng.ensure_net_events()
            if not self._ne_ok:
                log.warning("Журнал WFP недоступен — заблокированные попытки не считаю")
        if not self._ne_ok:
            return 0
        drops = eng.drops_since(self._ne_since, self._ours)
        if not drops:
            return 0
        self._ne_since = max(d.time for d in drops)
        by_app: dict[str, list] = {}
        for d in drops:
            by_app.setdefault(d.app, []).append(d.remote)
        parts = []
        for app, rem in sorted(by_app.items(), key=lambda kv: -len(kv[1])):
            top = max(set(rem), key=rem.count)
            parts.append(f"{app} ×{len(rem)}" + (f" ({top})" if top else ""))
        log.warning("Заблокировано: %s", ", ".join(parts))
        return len(drops)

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
                self._down_since = self._drop_at = time.monotonic()
                self._restarted = False
        if net.via_vpn:
            self._down_since = self._drop_at = None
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
        if self._ticks % 5 == 0:  # дерево процессов дорогое — раз в 5 с
            parents = [p for _, _, g in groups for p in g.values()]
            kids = [p for p in detect.descendants(parents) if apps.protectable(p, vpn_set)]
            known = detect.dedup(self.cfg.child_paths)
            if self.cfg.protect_children:
                new = [p for k, p in detect.dedup(kids).items() if k not in known]
                if new:
                    self.cfg.child_paths = sorted(known.values()) + sorted(new)
                    self.cfg.save()
                    log.info("Дочерний процесс под защитой: %s", ", ".join(sorted(new)))
            self._children_free = sorted({os.path.basename(p) for p in kids} if not self.cfg.protect_children
                                         else set())
            self._leaks = detect.leak_report()
        if self.cfg.protect_children:
            kids_on = {k: v for k, v in detect.dedup(self.cfg.child_paths).items()
                       if os.path.isfile(v) and apps.protectable(v, vpn_set)}
            if kids_on:
                groups.append(("children", "children", kids_on))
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

        closed: list[str] = []
        if (self.cfg.kill_on_drop and self._down_since is not None
                and time.monotonic() - self._down_since >= KILL_DELAY_S):
            self._down_since = None  # один раз на падение: запущенное заново вручную не трогаем
            closed = detect.kill_exes(paths.values())
            if closed:
                counts: dict[str, int] = {}
                for n in closed:
                    counts[n] = counts.get(n, 0) + 1
                log.warning("Закрыто при падении VPN: %s", ", ".join(f"{n} ×{c}" for n, c in sorted(counts.items())))

        if (self.cfg.restart_vpn and self._drop_at is not None and not self._restarted
                and time.monotonic() - self._drop_at >= RESTART_DELAY_S):
            self._restarted = True  # один раз на падение: если не помогло, дальше решает человек
            done = detect.restart_vpn_gui()
            log.warning("VPN не вернулся за %d с — перезапуск VPN-клиента: %s", RESTART_DELAY_S,
                        ", ".join(done) if done else "запущенный клиент не найден")

        self._ticks += 1
        attempts = 0
        if self.enabled:
            self._wfp_call(self._verify_and_sync)
            try:
                attempts = self._collect_drops()
            except (OSError, wfp.WfpError) as e:  # журнал — не защита: ошибка тут не трогает фильтры
                self._ne_ok = False
                log.warning("Журнал WFP: %s", e)

        if self.enabled:
            state = State.ONLINE if net.via_vpn else State.BLOCKED
        else:
            state = State.OFF if net.via_vpn else State.LEAK
        return Snapshot(state, self.enabled, net, sorted(paths.values()), {k for k in running if k in paths},
                        self.error, self.warning if self.enabled else None, self.cfg.mode,
                        self._system_active and self.enabled, self.cfg.allow_lan, list(self.cfg.custom_paths),
                        list(self.cfg.vpn_apps), dict(self.cfg.versions), self.cfg.versions_updated,
                        self._filters if self.enabled else 0, list(self._groups), list(self._statuses),
                        tun_adapter=self.cfg.tun_adapter, kill_on_drop=self.cfg.kill_on_drop, closed=closed,
                        attempts=attempts, protect_children=self.cfg.protect_children,
                        children_free=list(self._children_free), leaks=dict(self._leaks),
                        restart_vpn=self.cfg.restart_vpn, guard_anthropic=self.cfg.guard_anthropic,
                        stop_country=self.cfg.stop_country, stop_block=self.cfg.stop_block,
                        force_block=self.cfg.force_block and self.enabled)


# --- автозапуск через планировщик: обычный Run-ключ не умеет стартовать с правами админа без UAC ---

class UnsafeAutostart(OSError):
    """Собранный exe вне Program Files: автозапуск с правами админа из такой папки — повышение прав для любого."""


def _launch_cmd(exe: Path | None = None) -> tuple[str, str, str]:
    if exe is not None or getattr(sys, "frozen", False):
        exe = Path(exe or sys.executable)
        return str(exe), "--tray", str(exe.parent)
    exe = Path(sys.executable)
    pyw = exe.with_name("pythonw.exe")
    main = Path(__file__).with_name("main.py")
    return str(pyw if pyw.exists() else exe), f'"{main}" --tray', str(main.parent)


def _schtasks(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["schtasks", *args], capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)


def uninstall(engine: "wfp.Engine | None" = None) -> int:
    """Снимает все наши фильтры WFP и автозапуск. Папку с данными удаляет вызывающий:
    пока программа жива, её лог открыт."""
    own = engine is None
    e = engine or wfp.Engine()
    try:
        n = e.remove_all()
    finally:
        if own:
            e.close()
    if autostart_enabled():
        set_autostart(False)
    import installer
    installer.remove_entries()
    log.info("Удаление: снято фильтров %d, автозапуск убран", n)
    return n


def autostart_enabled() -> bool:
    return _schtasks("/Query", "/TN", TASK_NAME).returncode == 0


def autostart_command() -> str:
    """Какой exe запускает задача автозапуска; пусто — задачи нет."""
    r = _schtasks("/Query", "/TN", TASK_NAME, "/XML")
    if r.returncode:
        return ""
    xml = r.stdout.decode("utf-16", "replace") if r.stdout[:2] in (b"\xff\xfe", b"\xfe\xff") \
        else r.stdout.decode("utf-8", "replace")
    a, b = xml.find("<Command>"), xml.find("</Command>")
    return xml[a + 9:b].strip() if a >= 0 and b > a else ""


def autostart_unsafe() -> bool:
    """Задача поднимает с правами админа exe из папки, куда может писать любой процесс."""
    import installer
    cmd = autostart_command()
    return bool(cmd) and cmd.lower().endswith(".exe") and not installer.is_protected(cmd)


def set_autostart(on: bool, exe: Path | None = None) -> None:
    if not on:
        _schtasks("/Delete", "/TN", TASK_NAME, "/F")
        log.info("Автозапуск выключен")
        return
    import installer
    target = exe or (Path(sys.executable) if installer.frozen() else None)
    if target is not None and not installer.is_protected(target):
        raise UnsafeAutostart("для автозапуска Claude Guard нужно установить в Program Files")
    cmd, args, cwd = _launch_cmd(exe)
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
