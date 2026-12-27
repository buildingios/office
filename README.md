# Офис агентов 🏢

3D-дашборд команды агентов: виртуальный офис с менеджером, разработчиками, тестировщиками и ревьюерами. Настоящая доска задач из GitHub Projects висит на стене, а человечки ходят по офису: взяли задачу — идут к столу и «печатают», закончили — уходят на кухню к кофемашине или в лаунж к плазме с приставкой.

![вид сверху на офис, камеры под потолком не будет, крутите мышью](#)

## Запуск

```bash
git clone https://github.com/buildingios/office.git && cd office
bash office.sh
```

Откроется http://127.0.0.1:4747. Остановить: `bash office.sh stop`.

Другой порт: `OFFICE_PORT=4800 bash office.sh`. Посмотреть, как офис выглядит с работой, без реальных задач: http://127.0.0.1:4747/?demo

**Нужно:** python3. Для живой доски — `gh` (GitHub CLI) с доступом к проекту; без неё офис работает, но доска покажет «не отвечает». Three.js лежит в `vendor/`, интернет не нужен.

## Управление

- тянуть мышью — поворот и наклон камеры;
- колесо — приблизить/отдалить;
- вкладки под сценой: доска списком, кто чем занят, лента событий.

## Откуда данные

- **Доска** — GitHub Projects V2. По умолчанию: `buildingios/sales-rep-app`, проект `2`. Меняется переменными:

  ```bash
  OFFICE_BOARD_OWNER=myorg OFFICE_BOARD_REPO=myrepo OFFICE_BOARD_NUMBER=3 bash office.sh
  ```

  В колонках должны встречаться статусы: `Backlog, Ready, In progress, In review, Ready for test, Testing, Tested` (незнакомые попадают в «Ждёт тебя»).

- **События** — файл `events.jsonl` рядом со `server.py`. Кто чем занят сейчас, офис понимает из записей вида «SubagentStart/PreToolUse/Stop».

## Автособытия из ZCode (опционально)

Подключите хук в `.zcode/config.json` своего рабочего проекта — тогда каждый шаг агентов будет появляться в офисе сам:

```json
{
  "hooks": {
    "enabled": true,
    "events": {
      "PreToolUse":     [{ "hooks": [{ "type": "process", "command": "python3", "args": ["<путь до офиса>/zcode_hook.py"], "timeoutMs": 3000 }] }],
      "UserPromptSubmit": [{ "hooks": [{ "type": "process", "command": "python3", "args": ["<путь до офиса>/zcode_hook.py"], "timeoutMs": 3000 }] }],
      "Stop":           [{ "hooks": [{ "type": "process", "command": "python3", "args": ["<путь до офиса>/zcode_hook.py"], "timeoutMs": 3000 }] }]
    }
  }
}
```

Хук определяет роль субагента по имени (`developer`, `tester`, `reviewer`) и номер задачи по тексту команды (`#N`, `feature/N-`, `issue-N`).

## Заметки менеджера вручную

```bash
python3 note.py manager "Раздаёт задачи"                    # действие менеджера
python3 note.py start developer 46 agent-1 "Пишет тесты"    # агент сел за задачу
python3 note.py stop developer agent-1                      # агент закончил
```

## Файлы

| Файл | Что это |
|---|---|
| `office.sh` | запуск/остановка |
| `server.py` | локальный сервер: страница, `/state`, доска |
| `index.html` | 3D-сцена и панели |
| `note.py` | ручные события менеджера |
| `zcode_hook.py` | хук для автособытий ZCode |
| `vendor/three.module.js` | Three.js r160, чтобы работать без интернета |
| `events.jsonl` | живые события (в git не попадает) |
