# LiquidGram

Неофициальная сборка Windows-клиента **LiquidGram 0.7.0** на базе [MawGram 0.7.0](https://github.com/mawwki/MawGram) (Telegram Desktop + ExteraGram). Собирается бинарным патчингом готового портативного MawGram — без пересборки из исходников.

## Что внутри

- **Ребрендинг**: название LiquidGram, своя иконка, версия ресурса, фиолетовый акцент по умолчанию (`#9B72F2` / `9978c8`).
- **Полупрозрачные строки** главного меню и сгруппированных списков настроек (в покое ~24% альфы, при наведении ~36%) вместо плотных серых плашек.
- **«Фоны профилей»** — переключатель в *Настройки MargyGram → Фоны профилей* (`margy_profile_gradients`). Когда выключен, в профилях не показываются градиенты Margy и кастомные фоны Telegram Premium (цветовые профили, коллекционные фоны, emoji-паттерны). **По умолчанию выключен.**
- **Коты на панели ввода** отключены по умолчанию (`cats_enabled: false`).

## Скачать

Готовые файлы лежат в разделе [Releases](../../releases):

| Файл | Описание |
|---|---|
| `LiquidGram-0.7.0-setup-x64.exe` | Установщик (Inno Setup): ставит в `%LOCALAPPDATA%\Programs\LiquidGram`, создаёт ярлыки, без прав администратора. |
| `LiquidGram-0.7.0-portable-x64.zip` | Портативная версия. Распаковать и запустить `LiquidGram.exe`. |

> **В обоих архивах нет `tdata`** — данные аккаунта не входят в сборку. При первом запуске войдите в свой аккаунт; профиль создастся рядом с `LiquidGram.exe` в папке `tdata`.

## Настройки

Конфиг Extera/Margy: `tdata\extera.json` (создаётся при первом запуске).

- `margy_profile_gradients` — фоны профилей (по умолчанию `false`).
- `cats_enabled` — коты на панели ввода (по умолчанию `false`).
- `maw_accent_color` — акцент; при отсутствии используется фиолетовый по умолчанию.

## Сборка

Требования: Windows x64, Python 3.10+ (`pip install -r requirements.txt`), [Inno Setup 6](https://jrsoftware.org/isinfo.php) (для установщика).

```powershell
python build/build.py --mawgram-zip C:\path\to\MawGram-portable-x64.zip
# или скачать апстрим автоматически:
python build/build.py --version 0.7.0
# только портативка, без установщика:
python build/build.py --skip-setup --mawgram-zip C:\path\to\MawGram-portable-x64.zip
```

`build/build.py` выполняет:

1. Распаковку портативного MawGram.
2. `tools/rebrand/patch.py` — ребрендинг, иконка, версия, фиолетовый акцент, новая секция `.lgdata`.
3. `tools/rebrand/features_patch.py` — фичи: прозрачность строк, хуки «Фонов профилей», дефолты `cats_enabled=false` и `margy_profile_gradients=false`, новая секция `.lgcode`.
4. Сборку `dist/LiquidGram-<ver>-portable-x64.zip` и `dist/LiquidGram-<ver>-setup-x64.exe`.

## Обновление версии MawGram

Патчи в `tools/rebrand/*.py` — бинарные и привязаны к конкретным RVA/байтам MawGram 0.7.0. При обновлении апстрима нужно заново найти смещения (сигнатуры, функции `PaintGroupedRow`/`EffectiveColorProfile`/`EffectiveCollectible`, дефолты `Defaults()`) и поправить константы в начале скриптов; `build/build.py` и установщик менять не нужно. Патчеры проверяют исходные байты перед заменой и упадут с ошибкой, если версия не подходит.

## Структура

```
assets/icon/              иконки LiquidGram (ico + png)
build/build.py            оркестратор сборки (апстрим zip -> portable zip + setup exe)
build/liquidgram.iss      скрипт Inno Setup
build/portable-readme.txt README внутри архива/установки
tools/rebrand/patch.py            ребрендинг MawGram.exe -> LiquidGram.exe
tools/rebrand/features_patch.py   фичи (секция .lgcode + патчи)
tools/rebrand/*.json              таблицы RVA/литералов для patch.py (0.7.0)
```

## Бэкапы и откат

- Для отката к версии до фич используйте оригинальный `MawGram-portable-x64.zip` (апстрим) или резервные копии, которые не входят в репозиторий.

## Благодарности и лицензия

Проект основан на [MawGram](https://github.com/mawwki/MawGram) (GPL-3.0) и [Telegram Desktop](https://github.com/telegramdesktop/tdesktop). Распространяется под GPL-3.0; исходники апстрима и скрипты патчинга доступны в этом репозитории.
