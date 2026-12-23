# Grants Monitor — Монітор наукових грантів

**Вебкаталог наукових грантів та postdoc-позицій із повнотекстовим пошуком, дедлайнами й історією змін.**

*A public portfolio project for discovering and monitoring research funding opportunities, with a scheduled Python data pipeline, a PostgreSQL search index, and a Ukrainian-language web interface.*

[Відкрити сайт](https://grants-monitor.vercel.app/) · [Статус моніторингу](https://grants-monitor.vercel.app/?view=status) · [Стан проєкту](PROJECT_STATUS.md)

[![CI](https://github.com/Volodymyr75/grants-monitor/actions/workflows/check.yml/badge.svg)](https://github.com/Volodymyr75/grants-monitor/actions/workflows/check.yml)

> **Поточний етап (23.12.2026)** — Vercel та Neon працюють, CI проходить. Каталог містить 292 реальні записи (162 гранти, 127 postdoc, 3 конференційні пропозиції) з 11 джерел. Підтверджено автоматичні запуски 20–22 грудня, з яких перший успішний для всіх джерел. У двох наступних EURAXESS частково обмежив доступ до деталей через HTTP 429; інші десять джерел завершилися успішно. Доступні локальний Research Field, пошук, історія змін і показники охоплення.

## Що вміє проєкт

- Збирає публічні записи про відкриті й майбутні конкурси та postdoc-позиції з налаштованих джерел.
- Зберігає оригінальні назви, описи, умови участі, відомі бюджети й дедлайни з точністю джерела.
- Підтримує пошук за словами, фразами, `AND`/`OR`/`NOT` та українськими відповідниками ключових термінів.
- Фільтрує за типом, джерелом, статусом, датами й галузями EURAXESS; сортує за релевантністю, новизною та строками подання.
- Веде історію змін, дату останньої перевірки, стан та показники охоплення кожного запуску. Пакетний імпорт є ідемпотентним та захищеним токеном.

## Джерела

| Джерело | Початкове покриття |
|---|---|
| [EU Funding & Tenders](https://ec.europa.eu/info/funding-tenders/opportunities/portal/screen/home) | Відкриті й майбутні конкурси Horizon Europe через офіційний SEDIA API. |
| [EURAXESS](https://euraxess.ec.europa.eu/jobs/search) | Postdoc-картки з першої доступної публічної сторінки та повторна перевірка відомих активних записів. Пагінація обмежена через HTTP 403. |
| [НФДУ](https://nrfu.org.ua/contests/current-calls/) | Оголошені конкурси, PDF-умови та відібрані офіційні анонси. |
| [Humboldt Foundation](https://www.humboldt-foundation.de/en/apply/sponsorship-programmes/humboldt-research-fellowship) | Humboldt Research Fellowship, оголошені раунди. |
| [European Mathematical Society](https://euromathsoc.org/committee-european-solidarity) | European Solidarity, індивідуальні travel grants для математиків. |
| [ScienceForUkraine](https://scienceforukraine.eu/mtg/) | Micro Travel Grants, фінансування участі в конференціях. |
| [KTH](https://www.kth.se/lediga-jobb/rss/) | Офіційний RSS і англомовні деталі вакансій за можливості. |
| [TUM](https://jobs.tum.de/stellen) | Офіційний RSS, список і деталі postdoc. |
| [ETH Zürich](https://jobs.ethz.ch/site/index) | Публічний список і детальні картки. |
| [Jobbnorge](https://publicapi.jobbnorge.no/swagger/index.html) | Документований JSON API, короткі метадані вакансій із посиланнями. |
| [Aalto](https://www.aalto.fi/en/open-positions) | Публічні сторінки та вакансії за Workday reference. |

Збір обмежений порціями й правилами доступу джерел. П’ять нових postdoc-джерел пройшли малі реальні проби 19.12.2026. Список Research Field (363 значення) отримано з публічної форми EURAXESS. Фільтрація відбувається локально у каталозі. Повнота охоплення залежить від публічних сторінок, PDF та наявності точних дат. Деталі — [docs/sources.md](docs/sources.md).

## Архітектура

```mermaid
flowchart LR
    S["Джерела грантів"] --> C["Python-збирач"]
    A["GitHub Actions"] --> C
    C -->|"Захищений пакетний імпорт"| API["Vercel Node.js API"]
    API <-->|"SQL / GIN / транзакції"| DB[("Neon PostgreSQL")]
    UI["Vite + TypeScript"] -->|"Пошук і статус"| API
```

| Компонент | Технології |
|---|---|
| Frontend | Vite, TypeScript, CSS, Vercel |
| Backend | Node.js 24, TypeScript, Web-standard HTTP API, `pg` |
| Database | Neon PostgreSQL, JSONB, tsvector, GIN, SQL-міграції |
| Data pipeline | Python 3.12, HTTP/API та HTML-адаптери, GitHub Actions |
| Tests | Node Test Runner, PGlite (PostgreSQL), Python `unittest` |
| Hosting | Vercel Hobby + Neon Free, Frankfurt |

## Структура репозиторію

```text
src/                  Український вебінтерфейс
api/                  Vercel Function (вхідна точка)
server/               HTTP API, транзакційний імпорт, PostgreSQL
shared/               Модель даних і пошуковий синтаксис
collector/            Python-збирач та адаптери джерел
config/               Реєстр джерел, тематичний словник і Research Field
migrations/neon/      SQL-міграції PostgreSQL
scripts/              Локальний API, міграція, smoke-перевірка
tests/                API, search, build і adapter tests
.github/workflows/    CI та автоматичний збір
docs/                 Джерела, бюджет, Make
```

## Локальна розробка

Потрібні Node.js 24, pnpm 11.25 та Python 3.12.

```bash
pnpm install --frozen-lockfile
python3 -m pip install --require-hashes -r collector/requirements.txt
pnpm test
pnpm build
```

Для запуску використайте окрему dev-гілку Neon. Скопіюйте `.env.example` у `.env.local` і заповніть серверні параметри підключення, потім виконайте міграцію.

```bash
pnpm db:migrate
pnpm api:dev
```

В іншому терміналі запустіть `pnpm dev`. Vite проксіює API на порт 8787. TypeScript-тести використовують PostgreSQL у пам’яті через PGlite, а Python-тести — збережені реальні відповіді джерел. Перевірка доступності джерел без запису у базу:

```bash
python3 -m collector.main --probe
```

## Розгортання та автоматизація

1. Створіть Neon Free проєкт у Frankfurt. Виконайте `pnpm db:migrate` із `DATABASE_URL_UNPOOLED` або `DATABASE_URL` у локальному серверному середовищі. Міграції обліковуються у `schema_migrations`, повторний запуск безпечний.
2. Імпортуйте репозиторій у Vercel Hobby. Vite, збірка, output `dist` та регіон функції `fra1` визначені у `vercel.json`. У production Vercel після успішної збірки застосовує міграції через `pnpm db:migrate` (потрібні системна змінна `VERCEL_ENV` і серверний `DATABASE_URL`). Preview міграції не запускає.
3. У Vercel Environment Variables додайте `DATABASE_URL` (pooled Neon URI) і `INGEST_TOKEN` (випадковий токен, 32+ символи) до Production. Для генерації токена можна використати `openssl rand -hex 32`.
4. Перевірте `/api/status` і `/api/opportunities` після деплою. Обидва маршрути повертають JSON, включно з порожнім каталогом.
5. У GitHub Actions додайте repository secret `INGEST_TOKEN` — той самий токен, що на Vercel. Стандартна адреса API — `https://grants-monitor.vercel.app`; змінна `API_URL` (URL без `/api`) потрібна лише для іншого середовища. У [Collect grants](https://github.com/Volodymyr75/grants-monitor/actions/workflows/collect.yml) виберіть Run workflow → `all` і перевірте результат.

Підготовлено один плановий запуск щодня о 06:17 UTC. Ручний запуск доступний у будь-який час. `SCHEDULER=make` передає керування розкладом Make. Стандартні hosted runners у публічних GitHub-репозиторіях не списують спільний обчислювальний бюджет акаунта; окремо контролюються ліміти зберігання артефактів, Vercel та Neon. Деталі — [docs/hosting.md](docs/hosting.md).

Для ручного збору встановіть `API_URL` та `INGEST_TOKEN` у середовищі runner і виконайте `python3 -m collector.main --source all`. Для малої наскрізної проби збережіть реальний probe report і запустіть `python3 -m scripts.smoke` на тестовому API.

Секрети зберігаються у Vercel/GitHub Secrets та локальних непублічних env-файлах. У браузер вони не передаються. GET-маршрути каталогу публічні, POST-маршрути імпорту авторизовані.

## Документація

- [PROJECT_STATUS.md](PROJECT_STATUS.md) — готовність компонентів, історія реалізації та виправлення, пріоритетні наступні кроки.
- [docs/sources.md](docs/sources.md) — перевірки та реальні обмеження джерел.
- [docs/hosting.md](docs/hosting.md) — хмарні тарифи, оцінка витрат та експлуатація.
- [docs/make.md](docs/make.md) — альтернативне керування збором через Make.

Резервні копії PostgreSQL можна створювати через `pg_dump --format=custom` із прямим підключенням і зберігати приватно. Відновлення потрібно перевірити через `pg_restore` на окремій порожній гілці або базі. На Free вбудоване відновлення має короткий строк зберігання. Фактичний тест backup/restore залишається в плані.
