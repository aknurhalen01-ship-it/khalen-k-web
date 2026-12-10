# FamilySOS Desktop

Приёмник «Семейного SOS» для Windows: висит в трее, по сигналу мамы разворачивает окно поверх всех,
включает сирену до нажатия «Принято», отправляет короткий ответ. Контракт API — `API.md`.

## Сборка
`build.bat` → `.venv` + `dist\FamilySOS.exe` (PyInstaller, one-file, windowed).

## Настройка
Рядом с `FamilySOS.exe` положить `config.json` (образец — `config.example.json`; токен — `FAMILY_RECEIVER_TOKEN`
из `/opt/khalen-k/.env`). `config.json` никогда не коммитится и не загружается на сервер.

## Параметры запуска
- `--minimized` — сразу в трей (так запускает автозапуск из реестра HKCU\…\Run).
- `--mute` — без звука (для проверок).
- `--check N` — проверка только на чтение: `GET /list` + держать `/events` N секунд, затем выход
  (вывод в консоль — запускать через `.venv\Scripts\python.exe familysos.py --check 20`).

Журнал: `%LOCALAPPDATA%\FamilySOS\familysos.log` (токен и тексты сигналов туда не пишутся).
