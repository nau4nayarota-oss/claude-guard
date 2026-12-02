<div align="center">

<img src="docs/logo.png" width="120" alt="Claude Guard">

# CLAUDE GUARD

**Kill switch для Claude на Windows: без VPN — ни одного пакета с реального IP**

<sub>by pxn1kx</sub>

[![Release](https://img.shields.io/github/v/release/nau4nayarota-oss/claude-guard?style=flat-square&color=000000&labelColor=1c1c21)](https://github.com/nau4nayarota-oss/claude-guard/releases/latest)
[![Downloads](https://img.shields.io/github/downloads/nau4nayarota-oss/claude-guard/total?style=flat-square&color=000000&labelColor=1c1c21)](https://github.com/nau4nayarota-oss/claude-guard/releases)
![Windows](https://img.shields.io/badge/Windows-10%20%7C%2011-000000?style=flat-square&labelColor=1c1c21&logo=windows)
![Python](https://img.shields.io/badge/Python-3.14-000000?style=flat-square&labelColor=1c1c21&logo=python)
![WFP](https://img.shields.io/badge/engine-WFP-ff2340?style=flat-square&labelColor=1c1c21)
[![License](https://img.shields.io/badge/license-all%20rights%20reserved-000000?style=flat-square&labelColor=1c1c21)](LICENSE)

[Скачать](https://github.com/nau4nayarota-oss/claude-guard/releases/latest) · [Как работает](#-как-это-работает) · [Сборка](#-сборка-из-исходников) · [English](#-english)

<img src="docs/home.png" alt="Главный экран" width="100%">

</div>

---

## ⚡ Зачем

VPN отваливается внезапно: переподключение сервера, сон ноутбука, падение клиента. В эти секунды Claude Desktop и Claude Code продолжают ходить в сеть — уже **напрямую, с твоего реального IP**.

Claude Guard ставит фильтры прямо в сетевой стек Windows: процессам Claude разрешено выходить в интернет **только с адреса TUN-адаптера VPN** (и в localhost). Упал VPN — соединение режется ядром в момент попытки, без опроса и без окна утечки. Вернулся VPN — Claude сам переподключается, ничего перезапускать не нужно.

## 🧠 Как это работает

```mermaid
flowchart LR
    A["claude.exe<br/>cowork-svc.exe<br/>claude-ssh-proxy.exe …"] -->|connect| W{"WFP<br/>ALE_AUTH_CONNECT"}
    W -->|"источник = IP TUN"| OK["✓ через VPN"]
    W -->|loopback| LO["✓ localhost"]
    W -->|"источник = Ethernet / Wi-Fi"| X["✕ блок"]
```

- **Windows Filtering Platform напрямую**, а не правила брандмауэра: работает, даже если Windows Firewall выключен.
- **Persistent-фильтры**: живут в ядре, переживают перезагрузку, падение и закрытие программы. Сама программа нужна, чтобы подхватывать новые версии Claude и показывать статус.
- **Свой сублейер с максимальным весом** — чужие разрешающие правила не перебивают блок.
- **Проверка целостности**: раз в 5 секунд фильтры сверяются с WFP; если их кто-то снял — восстанавливаются, событие пишется в журнал.

### Почему не «убивать Claude при смене IP»

| | Убийство процесса по смене внешнего IP | **Claude Guard** |
|---|---|---|
| Реакция | после опроса внешнего сервиса (секунды) | мгновенно, в ядре |
| Утечка при падении VPN | есть: Claude успевает переподключиться напрямую | нет |
| Что с Claude | убит вместе с дочерними процессами, работа теряется | живёт и сам переподключается |
| Если программа не запущена | защиты нет | фильтры работают |
| Внешние запросы | постоянные запросы к сервисам IP | ноль |

## ✨ Возможности

- 🛡 **Два режима**: блокировать без VPN **только выбранные программы** или **весь компьютер** (пропускается только VPN-клиент, DHCP и, по желанию, локальная сеть)
- 🎯 **Адреса Anthropic — только через VPN** для любой программы: скрипты, MCP-серверы, `node`, даже сам VPN-клиент по правилу `direct` не достучатся до `api.anthropic.com` с реального IP
- 👪 **Дочерние процессы**: по желанию под защиту берутся `node`, `python`, `git`, MCP-серверы, которые запускает Claude
- 🔎 **Проверка утечек**: какую страну и IP видит claude.ai (запрос через VPN), DNS роутера мимо VPN — с кнопкой «Исправить», IPv6 мимо VPN, незащищённые дочерние процессы
- 🧱 **Журнал заблокированных попыток** из WFP: «claude.exe → 160.79.104.10:443 ×3» и счётчик в статистике; проверка целостности фильтров каждую секунду
- ⏹ По желанию: **закрывать программы**, если VPN не вернулся за 3 с; **перезапускать VPN-клиент**, если не вернулся за 30 с
- 📨 **Telegram**: уведомления о падении и возврате VPN через своего бота; **горячая клавиша** Ctrl+Alt+G
- 🧩 **Не только Claude**: готовые пресеты **Codex, ChatGPT, Cursor, Windsurf, VS Code, Chrome, Edge, Firefox, Яндекс Браузер** — тумблером; любые свои папки и exe
- 📡 **Поиск программ**: «В сети сейчас» — процессы с открытыми интернет-соединениями, «Установленные» — из реестра и Microsoft Store; защитить можно в один клик. VPN-клиент и системные файлы защитить нельзя — чтобы VPN не отрезал сам себя
- 🔍 **Автопоиск** всех exe Claude: Desktop (MSIX, все версии), Claude Code, `cowork-svc`, `claude-ssh-*`, `github-mcp-server`, `chrome-native-host`
- 🌐 **Любой VPN с сетевым адаптером**: Happ, xray, sing-box, v2ray, clash/mihomo, hiddify, nekobox, WireGuard, AmneziaVPN, OpenVPN, Cloudflare WARP, NordVPN, Proton, Surfshark, Mullvad и др. находятся сами — по имени и описанию адаптера; если VPN несколько, берётся тот, через который сейчас идёт трафик. Не нашёлся — адаптер выбирается вручную в настройках
- 📊 **Статистика**: время на VPN, падения, время без VPN, трафик через туннель, график за 5 минут
- 📜 **Журнал** с фильтрами: VPN / WFP / EXE / ошибки — видно, падал ли VPN на самом деле
- 🧾 **Версии Claude** и время последнего обновления
- 🔔 Уведомления в трее, автозапуск через планировщик (без UAC), сворачивание в трей
- ⬆️ **Автообновление** через GitHub Releases: автопроверка при запуске и раз в 6 часов, пуш в трее и «что нового» прямо в окне. Кнопка **«Обновить»** скачивает exe, сверяет SHA-256 с релизом, подменяет себя и перезапускается — фильтры WFP всё это время на месте. Прошлая версия сохраняется — **откат** одной кнопкой
- 🔒 **Свои запросы — только через VPN**: проверка обновлений, сборки и счётчик без VPN в сеть не выходят
- 🗑 **Полное удаление**: кнопка в настройках или `ClaudeGuard.exe --uninstall` — снимает фильтры и автозапуск, стирает данные
- 📦 **Установка в Program Files** одной кнопкой (и в мастере первого запуска): автозапуск с правами админа работает только оттуда — exe в «Загрузках» или в папке проекта может подменить любая программа
- ✍️ **Подписанные релизы**: каждое обновление подписано ключом автора (ECDSA P-256) и проверяется встроенной криптографией Windows — подменённый exe не поставится, даже если кто-то получит доступ к GitHub
- 🚩 **Стоп-страна**: если claude.ai видит твою реальную страну — тревога, а по желанию программы под защитой отрезаются и через VPN, пока маршрут не исправлен
- ⚡ Удалённый кем-то фильтр WFP возвращается сразу — Windows сама сообщает об удалении
- ❄️ Зимой поверх окна идёт лёгкий снег (выключается в настройках)
- 🎨 Темы **чёрная / графит / светлая**, языки **RU / EN**, полноэкранный режим (F11)

## 🖼 Скриншоты

<table>
<tr>
<td colspan="2"><img src="docs/apps.png" alt="Программы"><br><sub><b>Программы</b> — пресеты, свои папки, поиск активных в сети и установленных</sub></td>
</tr>
<tr>
<td width="50%"><img src="docs/stats.png" alt="Статистика"><br><sub><b>Статистика</b> — VPN, падения, трафик</sub></td>
<td width="50%"><img src="docs/settings.png" alt="Настройки"><br><sub><b>Настройки</b> — режимы, свои пути, VPN-клиент</sub></td>
</tr>
<tr>
<td><img src="docs/theme-graphite.png" alt="Графит"><br><sub>Тема <b>графит</b></sub></td>
<td><img src="docs/theme-light.png" alt="Светлая"><br><sub>Тема <b>светлая</b></sub></td>
</tr>
<tr>
<td><img src="docs/home-blocked.png" alt="VPN упал"><br><sub><b>VPN упал</b> — Claude отрезан</sub></td>
<td><img src="docs/logs.png" alt="Логи"><br><sub><b>Логи</b> с фильтрами</sub></td>
</tr>
</table>

Монстр на главной живой: дышит свечением, моргает, следит глазами за курсором; при падении VPN глаза наливаются красным, при выключенной защите — спит.

## 📦 Установка

1. Скачай `ClaudeGuard.exe` из [Releases](https://github.com/nau4nayarota-oss/claude-guard/releases/latest).
2. Запусти — попросит права администратора (без них WFP не трогается).
3. Нажми **«Включить защиту»**. Готово.

> [!NOTE]
> exe не подписан, поэтому SmartScreen и отдельные антивирусы могут ругаться — это типично для сборок PyInstaller. Исходники открыты, собрать exe можно самому (ниже). SHA-256 файла — в описании релиза.

**Проверка**: включи защиту и отключи VPN — Claude потеряет связь, статус станет «ОТРЕЗАН», в журнале появится `VPN упал`. Включи VPN — всё вернётся само.

## 🔧 Сборка из исходников

Тесты: `python -m pytest -q tests`.

Нужен Python 3.12+ (разрабатывалось на 3.14).

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

Собрать exe:

```powershell
pip install pyinstaller==6.22.3
pyinstaller --noconfirm ClaudeGuard.spec
```

Результат — `dist\ClaudeGuard.exe` (onefile, манифест `requireAdministrator`, иконка и версия внутри).

Собранный exe — только для себя: передавать и выкладывать сборки нельзя, см. [лицензию](#-лицензия).

## ⚙️ Режимы

| Режим | Что блокируется без VPN | Что остаётся |
|---|---|---|
| **Только Claude** | все найденные exe Claude | весь остальной ПК работает как обычно |
| **Весь компьютер** | весь исходящий трафик | VPN-клиент (прямой выход к серверу), DHCP, loopback, локальная сеть (галка) |

«Весь компьютер» не включится, пока не найден VPN-клиент: иначе фильтр отрезал бы и сам VPN. Перед включением программа показывает, кому будет разрешён прямой выход.

## 📁 Где что лежит

| Путь | Что там |
|---|---|
| `%APPDATA%\ClaudeGuard\config.json` | режим, адрес TUN, свои пути, VPN-клиент, версии Claude |
| `%APPDATA%\ClaudeGuard\ui.json` | тема, язык, уведомления |
| `%APPDATA%\ClaudeGuard\guard.log` | полный журнал событий |
| WFP, сублейер `5c7d2a0e-6f1b-4c1e-9a53-c1a0de9a7d01` | сами фильтры |

Снять всё одной кнопкой: **Настройки → Прочее → Снять все фильтры**.

## ⚠️ Ограничения

- Программы, которые Claude Code запускает сам (`git`, `python`, `node`, MCP-серверы), по умолчанию идут в сеть как обычно — включи **«Защищать дочерние процессы»** или режим **«Весь компьютер»**. К адресам Anthropic они в любом случае без VPN не выйдут.
- `claude.ai` живёт на общих адресах Cloudflare, поэтому по адресу его не закрыть. Если VPN-клиент пускает `claude.ai` напрямую (`direct`), это покажет «Проверка утечек» → «Claude видит».
- В режиме «Только Claude» Claude не видит локальную сеть (адреса 192.168.x.x и т.п.); localhost работает.
- Только Windows 10/11, нужны права администратора.

## 🗂 Структура

```
main.py      — точка входа, повышение прав, single instance
guard.py     — ядро: состояние, синхронизация фильтров, конфиг, автозапуск
wfp.py       — ctypes-обёртка Windows Filtering Platform
detect.py    — поиск exe Claude, VPN-клиента, TUN-адаптера, маршрута
apps.py      — пресеты программ, поиск установленных и процессов с сетью
ui.py        — главное окно, трей, фоновый поток опроса
uikit.py     — общая основа окна: стили, журнал, статистика сессии
pages/       — страницы: главная, программы, статистика, журнал, настройки
wizard.py    — мастер первого запуска
installer.py — установка в Program Files
netio.py     — свои запросы программы только через VPN
tg.py        — уведомления в Telegram
tools/release.py — релиз: тесты, сборка, подпись, публикация
tests/       — pytest
updates.py   — обновления и проверка официальной сборки через GitHub Releases
telemetry.py — анонимный счётчик активных установок
stats-worker/ — сервер счётчика (Cloudflare Worker + D1)
widgets.py   — кастомные виджеты, темы
monster.py   — анимированный монстр и иконки
i18n.py      — строки RU/EN
assets/      — слои монстра, иконка
```

## 📊 Анонимная статистика

Раз в сутки программа отправляет случайный ID установки и номер версии — так видно, сколько людей ею пользуется. IP-адрес, имя, данные о компьютере и сетевой активности не сохраняются. Считаются только установленные exe, запуски из исходников — нет. Выключается в *Настройки → О версии → «Анонимная статистика»*. Код сервера — [`stats-worker/`](stats-worker/worker.js).

## 📜 Лицензия

© 2026 pxn1kx. **Все права защищены.** Код открыт для просмотра, но это не open source.

- ✅ Можно бесплатно пользоваться программой на своих устройствах и собирать её для себя.
- ❌ Нельзя продавать, перезаливать, выкладывать на другие сайты и в чаты, распространять изменённые версии и использовать код, дизайн и логотип в своих проектах.
- 🔗 Делиться — только ссылкой на этот репозиторий.
- ⚠️ Программа предоставляется «как есть», без гарантий.

Полный текст — в [LICENSE](LICENSE).

---

## 🌍 English

**Claude Guard** is a kill switch for Claude on Windows. It installs persistent **Windows Filtering Platform** filters so that Claude processes may reach the internet **only from the VPN's TUN adapter address** (plus localhost). When the VPN drops, connections are blocked in the kernel at the moment they are attempted — no polling, no leak window, no killed processes. When the VPN comes back, Claude reconnects on its own.

**Highlights**

- Works even with Windows Firewall disabled (talks to WFP directly); filters survive reboots and app crashes
- Two modes: block **selected apps only** or the **whole computer** (VPN client, DHCP and optionally LAN stay allowed)
- Not only Claude: one-click presets for **Codex, ChatGPT, Cursor, Windsurf, VS Code, Chrome, Edge, Firefox, Yandex Browser**, any custom folder/exe, plus search through apps that are online right now or installed
- Auto-detects every Claude executable (Desktop MSIX, Claude Code, `cowork-svc`, `claude-ssh-*`, `github-mcp-server`, …) and the VPN adapter of any VPN — Happ, xray, sing-box, clash, WireGuard, AmneziaVPN, OpenVPN, Cloudflare WARP, NordVPN, Proton and more, by adapter name and description (with several VPNs, the one carrying traffic wins); or pick the adapter manually in Settings
- **Anthropic addresses are VPN-only for every app** — scripts, MCP servers, `node`, even the VPN client via a `direct` rule can't reach `api.anthropic.com` from your real IP; optional protection of Claude's child processes
- **Leak check**: the country and IP claude.ai sees (checked through the VPN), router DNS outside the VPN with a one-click fix, IPv6 outside the VPN, unprotected child processes
- **Blocked-attempts journal** from WFP net events; integrity check every second restores filters removed by anyone else
- Optional: close protected apps if the VPN isn't back in 3 s, restart the VPN client after 30 s, Telegram alerts via your own bot, Ctrl+Alt+G hotkey
- The app's own requests (updates, build check, statistics) go through the VPN only; one-click rollback to the previous version; full uninstall from Settings or `ClaudeGuard.exe --uninstall`
- One-click install to Program Files (the admin autostart only runs from there); releases are signed with the author's ECDSA P-256 key and verified with Windows CNG before an update is installed; "stop country" alert and optional block; removed WFP filters come back instantly; first-run wizard, tray quick actions, saved window size, seasonal snow
- Statistics, filtered logs, Claude version tracking, tray notifications, autostart via Task Scheduler
- Self-update via GitHub Releases: checks on start and every 6 hours, tray notification and release notes in the app; **Update** downloads the exe, verifies its SHA-256 against the release, swaps itself and restarts — WFP filters stay in place throughout
- Black / graphite / light themes, RU / EN, full-screen mode

**Install**: grab `ClaudeGuard.exe` from [Releases](https://github.com/nau4nayarota-oss/claude-guard/releases/latest), run it (admin rights required), press **Enable protection**.

**Build**: `pip install -r requirements.txt`, `python main.py`; exe — `pyinstaller --noconfirm ClaudeGuard.spec`.

**Anonymous statistics**: once a day the app sends a random install ID and its version so the author can see how many people use it. No IP address, name, PC or network data is stored; only the installed exe reports, not source runs. Turn it off in *Settings → About → Anonymous statistics*. Server code: [`stats-worker/`](stats-worker/worker.js).

**License**: © 2026 pxn1kx, **all rights reserved** — source-available, not open source. Free to use on your own devices and to build for yourself; selling, re-uploading, redistributing, publishing modified versions or reusing the code, design or logo is not allowed. Share a link to this repository only. Provided as is, without warranty. Full text: [LICENSE](LICENSE).

---

<div align="center">
<sub>Не связан с Anthropic. Claude — товарный знак Anthropic PBC. · Not affiliated with Anthropic. Claude is a trademark of Anthropic PBC.</sub>
<br><br>
<img src="docs/logo.png" width="36" alt=""><br>
<sub><b>pxn1kx</b> · © 2026 · все права защищены · all rights reserved</sub>
</div>
