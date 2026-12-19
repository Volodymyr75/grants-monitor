# Монітор наукових грантів

Невеликий некомерційний довідник відкритих і майбутніх грантів та postdoc-позицій. Український каталог з оригінальними текстами, дедлайнами, повнотекстовим пошуком та історією змін.

**Архітектура:** Vite/TypeScript на Vercel Hobby, Node.js Functions у `api/`, Neon PostgreSQL, Python 3.12 та GitHub Actions. Make може керувати запуском через workflow dispatch і callback. Секрети залишаються у серверному середовищі.

## Хмарний запуск

1. Створіть Neon Free проєкт у Frankfurt, гілку production. Застосуйте `migrations/neon/001_catalog.sql` через `pnpm db:migrate` (потрібен direct connection string у `DATABASE_URL_UNPOOLED` або `DATABASE_URL` у локальному `.env.local`). Міграція ідемпотентна завдяки `schema_migrations`. Якщо схему вже створено цим репозиторієм, повторно виконувати DDL вручну не потрібно.
2. Імпортуйте цей репозиторій у Vercel під Hobby. Framework Vite, build `pnpm build`, output `dist`, функції `fra1` визначені у `vercel.json`.
3. У Vercel → Project → Settings → Environment Variables: додайте `DATABASE_URL` (Neon Connect, pooled connection string), `INGEST_TOKEN` (власний випадковий токен, 32+ символи). Застосуйте до Production, виконайте Deploy/Redeploy. Для токена можна використати `openssl rand -hex 32` у власному терміналі. Тримайте значення поза Git, чатами та браузерним кодом.
4. Перевірте `https://<project>.vercel.app/api/status` і `/api/opportunities`. Обидва мають повернути JSON, навіть при порожньому каталозі. Забезпечте, щоб production URL був доступний GitHub runner.
5. GitHub → Settings → Secrets and variables → Actions. Додайте variable `API_URL` = production Vercel URL без `/api`, secret `INGEST_TOKEN` = той самий токен, що на Vercel. У Actions → Collect grants → Run workflow запустіть `all`. Перевірте статус, пошук та збереження записів. Далі workflow працює о 06:17 та 18:17 UTC; `SYNC_FREQUENCY=daily` залишає ранок. `SCHEDULER=make` відключає плановий збір GitHub на користь Make.

## Локальна розробка й тести

Потрібні Node 24, pnpm 11.25 та Python 3.12. `pnpm install --frozen-lockfile`, `pnpm test`, `pnpm build`.

Автоматичні TypeScript-тести використовують PostgreSQL у пам’яті через PGlite. Python-тести працюють на збережених відповідях реальних джерел. Для локального запуску підключіть окрему dev-гілку Neon через `.env.local` (приклад у `.env.example`), `pnpm db:migrate`, `pnpm api:dev` і в іншому терміналі `pnpm dev`. Vite проксіює API на порт 8787. Перевірка мережі джерел без запису: `python3 -m collector.main --probe`.

Для ручного збору встановіть `API_URL` та `INGEST_TOKEN` у середовищі runner і виконайте `python3 -m collector.main --source all`. Для малої наскрізної проби збережіть реальний probe report і запустіть `python3 -m scripts.smoke` на тестовому API; він позначає порції як partial/manual_probe, а повтор їх пакетів перевіряє на ідемпотентність.

## Резервування та обмеження

Використовуйте direct Neon connection (server-only secret) для `pg_dump --format=custom` у приватне сховище. Перевірте відновлення через `pg_restore` на окремій порожній гілці/базі. Free має обмежений вбудований history retention, тому зберігайте незалежні копії. Не відновлюйте поверх production для проби. Фактичний перевірений restore є критерієм готовності деплою.

Докладно: [джерела](docs/sources.md), [хостинг та бюджет](docs/hosting.md), [Make](docs/make.md). Початкові джерела мають обмежене покриття: Horizon Europe та явні postdoc-картки EURAXESS. Конференційне фінансування потребує додаткових адаптерів. Каталог публічний, записи та технічні операції імпорту захищені токеном; приватний доступ до читання можна додати окремо.
