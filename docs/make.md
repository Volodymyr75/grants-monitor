# Make як оркестратор збору

GitHub Actions є виконавцем Python-збирача. Make може керувати розкладом без обходу джерел по одному запису.

1. У GitHub створіть fine-grained token для конкретного репозиторію з Actions: write (dispatch) і Metadata: read. Збережіть його у з'єднанні Make. У GitHub Actions variables встановіть `SCHEDULER=make` тільки після перевірки сценарію Make.
2. Schedule сценарію один раз на день о 06:17 UTC. Tools → Set variable: `run_id` — унікальний стабільний ID на запуск (літери, цифри, крапка, двокрапка, дефіс; до 100 символів).
3. HTTP → Make a request: POST `https://api.github.com/repos/OWNER/REPO/actions/workflows/collect.yml/dispatches`, `Authorization: Bearer <secret>`, JSON `{"ref":"main","inputs":{"run_id":"<run_id>","source":"all"}}`. 204/успішна відповідь означає прийняття запуску. Створіть pending record у Data Store для цього `run_id`.
4. Окремий сценарій Webhooks → Custom webhook з API key. У GitHub Actions secrets внесіть `MAKE_CALLBACK_URL` і `MAKE_CALLBACK_KEY`. Збирач надсилає JSON `run_id`, `started_at`, `duration_seconds`, `state`, `sources` (для кожного `source_id`, `run_id`, `state`, `records`, `errors`, `coverage`), заголовок `x-make-apikey`.
5. Data Store → Get a record за `run_id`, потім Update a record. Повторний callback з тим самим фінальним статусом не генерує повторне сповіщення. За відсутності callback по завершенні 30 хвилин перевірте GET `/api/runs/<run_id>:<source_id>` для кожного активного ID з `config/sources.json` для `all`. Якщо всі активні джерела мають кінцеві стани, оновіть запис. Якщо немає run або він завис, перевірте GitHub Actions run. Не вважайте dispatch завершеним збором.

Оренда та ідемпотентні пакетні ключі зберігаються у Neon. Make виконує лише кілька модулів на запуск; лічильник кредитів потрібно перевірити на фактичному сценарії. Сценарій ще не розгорнуто. Для повернення до початкового розкладу GitHub видаліть значення `SCHEDULER=make` і вимкніть Make schedule.
