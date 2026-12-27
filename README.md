# RoadCraft Mod Manager

Универсальный десктопный менеджер модов для **RoadCraft** (Windows, Python 3.10+, без сторонних зависимостей).

## Возможности

- **Управление `.pak` без ручного WinRAR/7-Zip:** пересобирает `default_other.pak`, `default_ssl.pak`, `resources.pak` (поддерживает и несжатые, и сжатые DEFLATE-записи) и автоматически генерирует `.pak.cache`.
- **Поддержка двух типов модов:**
  - **Файловые моды с Nexus Mods** (`.zip` или папка для `default_other.pak` — включая «короткие» архивы без префикса `ssl/...`, пути определяются автоматически);
  - **Динамические SSL-моды** (с манифестом `mod.json` типа `ssl_patch`, например [**Route Autopilot**](https://github.com/FujiwaraNooMokou/roadcraft-route-autopilot) — компилируются под актуальную версию игры и точечно патчат файлы поверх остальных модов без перезаписи).
- **Защита от обновлений Steam:** автоматически обнаруживает обновление игры, проверяет формат `.cache`, обновляет `backup/` свежими оригиналами и пересобирает моды до касания файлов игры.
- **Безопасный откат («Вернуть оригиналы»):** восстанавливает чистые `.pak` + `.cache` из `backup/` и никогда не откатит обновлённую игру старым бэкапом.
- **Анализ конфликтов:** показывает совпадения файлов между модами, порядок загрузки (`↑`/`↓`) и совместимые наложения.
- **Вкладка «Сейвы и бэкапы»:** автопоиск слотов `SLOT_*`, создание сжатых снимков с метками и списком активных модов, восстановление с автоматическим страховочным бэкапом.
- **Кнопка запуска игры** через Steam (`AppID 2104890`).

## Быстрый старт

1. Убедитесь, что установлен **Python 3.10+** (добавлен в `PATH`).
2. Скачайте `roadcraft-mod-manager-v1.0.0.zip` со страницы [Releases](https://github.com/FujiwaraNooMokou/roadcraft-mod-manager/releases) и распакуйте.
3. Запустите `RoadCraftModManager.bat` двойным кликом.
4. При необходимости укажите папку игры через **«Обзор...»**.
5. Добавьте моды через **«+ ZIP»** или **«+ Папка»** (например, [Route Autopilot](https://github.com/FujiwaraNooMokou/roadcraft-route-autopilot/releases) или моды с Nexus), отметьте нужные галочкой и нажмите **«Применить в игру»** (игра должна быть закрыта).

Также доступен CLI:
```powershell
powershell -ExecutionPolicy Bypass -File tools/mod.ps1 status
powershell -ExecutionPolicy Bypass -File tools/mod.ps1 check
powershell -ExecutionPolicy Bypass -File tools/mod.ps1 install
powershell -ExecutionPolicy Bypass -File tools/mod.ps1 uninstall
```

## Дисклеймер

Неофициальный инструмент сообщества. Не содержит оригинальных файлов игры и не связан с Saber Interactive или Focus Entertainment.
