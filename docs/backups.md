# Снимки базы данных: как делать, проверять и восстанавливать

Документ общий для ботов на этом сервере (перенесён из max_parser
16.10.2026). Процедура одна, отличаются только значения из таблицы ниже.
Значение, помеченное «проверить», перед первым снимком по этой процедуре
сверяется на сервере, а не переписывается отсюда.

| Переменная | max_parser | news_parser | Что это |
|---|---|---|---|
| `BOT_DIR` | `/root/bots/max_parser` | `/root/bots/news_parser` | папка бота |
| `DB` | `data/news.db` | `data/news.db` | файл базы SQLite относительно `BOT_DIR` |
| `SERVICE` | `max_news_parser` | `news_parser` | сервис systemd |
| `BACKUP_DIR` | `/root/backups/max_parser` | `/root/backups/news_parser` | куда кладутся снимки (права 700, файлы 600) |
| режим журнала | WAL (01.10.2026) | проверить: `PRAGMA journal_mode` | см. ниже |

В режиме WAL рядом с файлом базы бывают `news.db-wal` и `news.db-shm`.
Простое копирование файла `news.db` при работающем боте может дать неполный
снимок, поэтому снимок делается только так, как описано ниже, в любом режиме.

## Когда делать снимок

Перед каждой выкаткой, которая меняет данные или схему базы: миграции, новые
фоновые задачи, которые переписывают записи, массовые правки. Примеры:
перед #51 (слой базы данных) и #54 (медиа заранее) в max_parser. Изменения, которые
базу не трогают, снимка не требуют.

## Как сделать снимок

Работает при запущенном боте: встроенный в SQLite механизм резервного
копирования (backup API) даёт целостную копию даже во время записи.

```
( umask 077 && mkdir -p -m 700 BACKUP_DIR && cd BOT_DIR && python3 -c "import sqlite3; s=sqlite3.connect('DB'); d=sqlite3.connect('BACKUP_DIR/news_ГГГГММДД_before_ЧТО.db'); s.backup(d); d.close(); print(sqlite3.connect('BACKUP_DIR/news_ГГГГММДД_before_ЧТО.db').execute('select count(*) from posts').fetchone())" )
```

Скобки - подоболочка: `umask 077` действует только на эту команду, снимок
получает права `600`. Имя файла: дата и что выкатывается, например
`news_20261001_before_media_preload.db`. Команда печатает число постов в
снимке: оно должно быть того же порядка, что и в рабочей базе.

## Как проверить снимок

Не трогая рабочую базу: копия во временной папке, проверка целостности и
числа записей, копия удаляется.

```
mkdir -p /tmp/restore_test && cp BACKUP_DIR/СНИМОК.db /tmp/restore_test/news.db && python3 -c "
import sqlite3; c=sqlite3.connect('/tmp/restore_test/news.db')
print('integrity', c.execute('PRAGMA integrity_check').fetchone()[0])
for t in ('posts','scheduled_posts','sources','folders','autopilot_settings'): print(t, c.execute(f'select count(*) from {t}').fetchone()[0])
" && rm -r /tmp/restore_test
```

Ожидается `integrity ok` и ненулевые числа. Эти пять таблиц есть у обоих
ботов.

Проверено у max_parser 01.10.2026 на `news_20261001_before_media_preload.db`:
`integrity ok`, posts 6662.

## Как восстановить

Восстановление базы почти всегда идёт вместе с откатом кода: код, который
переписал данные, должен быть откачен до того же момента, иначе он перепишет
их снова.

1. Откатить код (`git revert` нужного коммита, push, `git pull` на сервере).
2. Остановить бота: `systemctl stop SERVICE`.
3. Убрать текущую базу **вместе с** `-wal` и `-shm`, не удаляя: если оставить
   старый `-wal` рядом с восстановленным файлом, SQLite применит его к
   снимку и испортит базу.
   ```
   cd BOT_DIR && mkdir -p data/broken_ГГГГММДД && mv data/news.db data/news.db-wal data/news.db-shm data/broken_ГГГГММДД/ 2>/dev/null; ls data/broken_ГГГГММДД
   ```
4. Положить снимок: `cp BACKUP_DIR/СНИМОК.db BOT_DIR/DB`.
5. Запустить: `systemctl start SERVICE && sleep 5 && systemctl status SERVICE --no-pager | head -5`.
6. Проверить в боте основные экраны и лог на ошибки.
7. Папку `data/broken_ГГГГММДД` удалить, когда станет ясно, что она не нужна
   (отдельным решением).

Шаги 3-5 на рабочей базе ещё не выполнялись ни у одного бота. Проверены
команда снимка и целостность снимка на копии (см. выше).

## Общие книжки каналов (`/root/bots/shared/*.db`)

`tg_identity.db` и `vk_identity.db` пишут **оба** бота, с bots-core v0.6.0 в
режиме WAL (`bots_core/_store.py`). Снимок - тем же backup API, куда угодно,
например перед выкаткой, которая меняет книжки:

    ( umask 077 && mkdir -p -m 700 /root/backups/shared && cd /root/bots/shared && python3 -c "
    import sqlite3
    for n in ('tg_identity', 'vk_identity'):
        s = sqlite3.connect(f'file:{n}.db?mode=ro', uri=True)   # нет файла - ошибка, а не пустой снимок
        d = sqlite3.connect(f'/root/backups/shared/{n}_ГГГГММДД_before_ЧТО.db')
        s.backup(d); d.close(); s.close(); print(n, 'ok')
    " )

Восстановление отличается от базы бота: остановить нужно **оба** бота (иначе
второй держит `-wal` и допишет его в снимок), убрать файл вместе с `-wal` и
`-shm` (не удаляя), положить снимок, запустить оба. Порядок предложен чатом
news_parser 11.11.2026. Останавливать - каждого в его окне перезапуска
(`docs/server.md`, у ботов - `docs/operations.md`); не ждать окна можно только
при аварии, понимая, что прерванный цикл сбора потеряет свои незаписанные
посты.

1. Остановить оба бота, каждого в его окно: `systemctl stop max_news_parser`, `systemctl stop news_parser`
2. `cd /root/bots/shared && mkdir -p broken_ГГГГММДД && mv tg_identity.db tg_identity.db-wal tg_identity.db-shm broken_ГГГГММДД/ 2>/dev/null; ls broken_ГГГГММДД`
3. `cp /root/backups/shared/tg_identity_ГГГГММДД_before_ЧТО.db /root/bots/shared/tg_identity.db`
4. `systemctl start max_news_parser news_parser` - каждый в своё окно перезапуска (`docs/server.md`).

Потерять книжку не страшно: каналы найдутся заново, ценой поисков
(ResolveUsername) в первые циклы; паузы FloodWait пропадут. Поэтому
восстанавливать стоит только испорченную книжку, а не устаревшую.

## Сколько хранить

- Снимок перед выкаткой удаляется через 14 дней, если откат не понадобился.
  Удаление - отдельным решением, как любое удаление на сервере.
- Копия репозитория на момент переноса в git (`max_parser_20260927.bundle`
  у max_parser) хранится всегда.
- Код хранится в GitHub; копии файлов `.bak` рядом с кодом не делаются.

Какие снимки лежат сейчас - `ls -la BACKUP_DIR` на сервере: дата и повод в
имени файла, срок удаления считается от даты в имени.
