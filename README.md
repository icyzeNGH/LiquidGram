# LiquidGram

Неофициальная сборка Windows-клиента **LiquidGram 0.8.0** на базе [MawGram 0.7.0](https://github.com/mawwki/MawGram) (Telegram Desktop + ExteraGram). Собирается бинарным патчингом готового портативного MawGram — без пересборки из исходников.

## Что внутри

- **Ребрендинг**: название LiquidGram, своя иконка, версия 0.8.0 (ресурс `0.8.0.0` и версия автоапдейтера), фиолетовый акцент по умолчанию (`#9B72F2` / `9978c8`).
- **Собственный автоапдейтер**: проверка и загрузка обновлений идут с релизов [`icyzeNGH/LiquidGram`](https://github.com/icyzeNGH/LiquidGram), ассеты выбираются по префиксу `LiquidGram-` (`LiquidGram-<ver>-setup-x64.exe` / `LiquidGram-<ver>-portable-x64.zip`), скрипт портативного обновления переименован под `LiquidGram.exe`.
- **Полупрозрачные строки** главного меню и сгруппированных списков настроек (в покое ~24% альфы, при наведении ~36%) вместо плотных серых плашек.
- **«Фоны профилей»** — переключатель в *Настройки MargyGram → Фоны профилей* (`margy_profile_gradients`). Когда выключен, в профилях не показываются градиенты Margy и кастомные фоны Telegram Premium (цветовые профили, коллекционные фоны, emoji-паттерны). **По умолчанию выключен.**
- **Коты на панели ввода** отключены по умолчанию (`cats_enabled: false`).
- **LiquidGlass в ленте каналов**: фон ленты — размытые обои с тинтом (как в списке чатов), стеклянные топбар, вкладки каналов (активная пилюля), панель ввода и закреплённое сообщение. Контекстное и всплывающие меню остались стандартными.

## Скачать

Готовые файлы лежат в разделе [Releases](../../releases):

| Файл | Описание |
|---|---|
| `LiquidGram-0.8.0-setup-x64.exe` | Установщик (Inno Setup): ставит в `%LOCALAPPDATA%\Programs\LiquidGram`, создаёт ярлыки, без прав администратора. |
| `LiquidGram-0.8.0-portable-x64.zip` | Портативная версия. Распаковать и запустить `LiquidGram.exe`. |

> **В обоих архивах нет `tdata`** — данные аккаунта не входят в сборку. При первом запуске войдите в свой аккаунт; профиль создастся рядом с `LiquidGram.exe` в папке `tdata`.

## Автообновление

Встроенный апдейтер (`Настройки → Обновления`) проверяет `https://api.github.com/repos/icyzeNGH/LiquidGram/releases/latest` (или список релизов, если включены бета-версии), сверяет тег с версией `0.8.0` и скачивает подходящий ассет релиза:

- для установленной версии (рядом есть `unins000.exe`) — `LiquidGram-<ver>-setup-x64.exe`;
- для портативной — `LiquidGram-<ver>-portable-x64.zip` (распаковывается и применяется скриптом PowerShell после выхода приложения, с проверкой SHA-256, бэкапом и откатом при ошибке запуска).

Чтобы выпустить обновление, достаточно опубликовать GitHub-релиз с тегом `vX.Y.Z` (выше текущей версии) и приложить к нему `LiquidGram-X.Y.Z-setup-x64.exe` и/или `LiquidGram-X.Y.Z-portable-x64.zip`; GitHub сам отдаёт `digest: sha256:...` для ассетов релиза. Релиз не должен быть черновиком или pre-release, иначе `releases/latest` его не увидит.

Настройки в `tdata\extera.json`:

- `auto_update` — `1` (по умолчанию): скачивать и устанавливать обновление после выхода; `0`: только скачивать и показывать в окне обновлений.
- `exd_update_beta` — `true`: смотреть список релизов (включая pre-release) вместо `latest`.
- `exd_update_skip` — тег версии, которую не предлагать.

## Настройки

Конфиг Extera/Margy: `tdata\extera.json` (создаётся при первом запуске).

- `margy_profile_gradients` — фоны профилей (по умолчанию `false`).
- `cats_enabled` — коты на панели ввода (по умолчанию `false`).
- `maw_accent_color` — акцент; при отсутствии используется фиолетовый по умолчанию.

## Сборка

Требования: Windows x64, Python 3.10+ (`pip install -r requirements.txt`), [Inno Setup 6](https://jrsoftware.org/isinfo.php) (для установщика).

```powershell
# LiquidGram 0.8.0 из кэшированного/указанного MawGram 0.7.0
python build/build.py --mawgram-zip C:\path\to\MawGram-portable-x64.zip
# или скачать апстрим автоматически (--mawgram-version по умолчанию 0.7.0):
python build/build.py --version 0.8.0 --mawgram-version 0.7.0
# только портативка, без установщика:
python build/build.py --skip-setup --mawgram-zip C:\path\to\MawGram-portable-x64.zip
```

`build/build.py` выполняет:

1. Распаковку портативного MawGram (версия апстрима — `--mawgram-version`, по умолчанию `0.7.0`).
2. `tools/rebrand/patch.py --version <ver> --repo <owner/repo>` — ребрендинг, редирект всех ссылок апдейтера/репозитория на `icyzeNGH/LiquidGram`, версия в ресурсе и в апдейтере, иконка, фиолетовый акцент, новая секция `.lgdata`.
3. `tools/rebrand/features_patch.py` — фичи: прозрачность строк, хуки «Фонов профилей», дефолты `cats_enabled=false` и `margy_profile_gradients=false`, новая секция `.lgcode`.
4. Сборку `dist/LiquidGram-<ver>-portable-x64.zip` и `dist/LiquidGram-<ver>-setup-x64.exe`.

## Обновление версии LiquidGram (без обновления апстрима)

Версия LiquidGram задаётся параметром `--version` (по умолчанию `0.8.0`) и прокидывается в `patch.py`; менять константы в патчерах не нужно:

- `kExteraBase` в апдейтере (`0.7.0` → `X.Y.Z`, только версии из 5 символов вида `0.7.6`) — перезаписывается на месте;
- строки `LiquidGram/0.7.0` и `Mozilla/5.0 LiquidGram/0.7.0` → `LiquidGram/<ver>`;
- ресурс версии exe: `FileVersion`/`ProductVersion` = `<ver>.0`, `VS_FIXEDFILEINFO` = `<ver>.0`;
- имена ассетов: `LiquidGram-<ver>-setup-x64.exe`, `LiquidGram-<ver>-portable-x64.zip`.

Пример выпуска 0.8.0:

```powershell
python build/build.py --version 0.8.0 --mawgram-version 0.7.0
```

Затем обновите `README.md`, `build/liquidgram.iss` (дефолты) и опубликуйте релиз `v0.8.0` с собранными файлами из `dist/` и `SHA256SUMS-0.8.0.txt`.

## Обновление версии апстрима MawGram/Telegram

Патчи в `tools/rebrand/*.py` — бинарные и привязаны к конкретным RVA/байтам MawGram 0.7.0 (и его строковым таблицам `tools/rebrand/*.json`). При обновлении апстрима нужно:

1. Скачать новый `MawGram-portable-x64.zip` и `MawGram-<ver>-source.zip`.
2. Перегенерировать `inventory.json` / `ascii_inv.json` / `direct_refs.json` под новый `MawGram.exe` и заново найти смещения (сигнатуры, `PaintGroupedRow`/`EffectiveColorProfile`/`EffectiveCollectible`, дефолты `Defaults()`, версия ресурса, `kExteraBase`, скрипт PowerShell, таблицы строк апдейтера).
3. Поправить константы в начале `patch.py` и `features_patch.py`, затем собрать: `python build/build.py --mawgram-version <new> --version <LiquidGram ver>`.

Патчеры проверяют исходные байты/строки перед заменой и упадут с ошибкой, если версия апстрима не подходит.

## API-ключи Telegram

Форк использует встроенные ключи (`api_id`/`api_hash`) из апстрима; собственные ключи с `my.telegram.org` можно добавить в исходники (`Maw::EffectiveApiId`/`EffectiveApiHash` в `extera/maw_api_credentials.h`), но для бинарной сборки это потребовало бы пересборки или отдельного патча строк. На 0.8.0 оставлены встроенные ключи.

## Структура

```
assets/icon/              иконки LiquidGram (ico + png)
build/build.py            оркестратор сборки (апстрим zip -> portable zip + setup exe)
build/liquidgram.iss      скрипт Inno Setup
build/portable-readme.txt README внутри архива/установки
tools/rebrand/patch.py            ребрендинг MawGram.exe -> LiquidGram.exe (версия, редирект апдейтера)
tools/rebrand/features_patch.py   фичи (секция .lgcode + патчи)
tools/rebrand/*.json              таблицы RVA/литералов для patch.py (0.7.0)
```

## Бэкапы и откат

- Для отката к версии до фич используйте оригинальный `MawGram-portable-x64.zip` (апстрим) или резервные копии, которые не входят в репозиторий.

## Благодарности и лицензия

Проект основан на [MawGram](https://github.com/mawwki/MawGram) (GPL-3.0) и [Telegram Desktop](https://github.com/telegramdesktop/tdesktop). Распространяется под GPL-3.0; исходники апстрима и скрипты патчинга доступны в этом репозитории.
