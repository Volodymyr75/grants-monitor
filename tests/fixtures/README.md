# Походження фікстур

Отримано 2026-11-14 прямими HTTPS-запитами, без логіну.

- sedia-detail.json: metadata англійського результату офіційного Topic Details/Search API для HORIZON-MSCA-2024-PF-01-01. Вилучено технічні поля, переклади й latestInfos; значення доменних полів збережені. Історичний тест, не початкове наповнення каталогу.
- euraxess-postdoc.html: релевантна частина https://euraxess.ec.europa.eu/jobs/480392.
- euraxess-other.html: релевантна частина https://euraxess.ec.europa.eu/jobs/480394 для відсікання не-postdoc.
- euraxess-list.html: посилання на вакансії з https://euraxess.ec.europa.eu/jobs/search; скорочено до anchor-елементів.
- euraxess-robots.txt: фактична відповідь https://euraxess.ec.europa.eu/robots.txt.

Тестові змінені дедлайни створюються лише в in-memory SQLite тесті. Live probe виконується окремо й не бере дані з цих файлів.
