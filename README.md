# muzalin-auto

Автоматический выпуск роликов для YouTube-канала muzalinAI (шортсы по ~65 секунд и длинные по 6-10 минут).
Управление через Telegram-бота, всё работает на бесплатных минутах GitHub Actions (репозиторий должен быть публичным).

## Как это работает

- Workflow `poll` запускается циклом на ~5 часов, держит «долгий опрос» Telegram и сам стартует следующий запуск.
  Кнопки срабатывают за секунды, ручной запуск не нужен. Раз в час расписание подстраховывает цепочку.
- Утренние темы бот присылает сам в 03:00 UTC (10:00 по Бангкоку и Томску), время и дни длинных видео задаются в `config.yaml`, блок `schedule`.
- Внизу чата две кнопки: «▶ Шортс сейчас» и «▶ Длинное видео сейчас» (появляются после команды /start).
- Команды: `/start`, `/short`, `/long`, `/status`, `/reset`, `/restart` (перезапуск бота с новым кодом), `/insert текст`, `/noinsert`.
- Правки `config.yaml` подхватываются сами (раз в 10 минут), правки кода: цикл сам перезапустится.

## Секреты GitHub (Settings → Secrets and variables → Actions)

Обязательные: `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `YOUTUBE_API_KEY`, `YT_CLIENT_ID`, `YT_CLIENT_SECRET`, `YT_REFRESH_TOKEN`, `PIXABAY_API_KEY`.

Нейросеть (достаточно одного ключа, чем больше, тем надёжнее; порядок задан в `config.yaml`, `llm_providers`):
`CEREBRAS_API_KEY`, `MISTRAL_API_KEY`, `CLOUDFLARE_ACCOUNT_ID` + `CLOUDFLARE_API_TOKEN`, `GROQ_API_KEY`, `OPENROUTER_API_KEY`.

Проверка всех ключей: Actions → check → Run workflow.
