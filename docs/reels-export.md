# Офлайн-копия для Reels

Возьмите мастер Shorts и соседнюю квитанцию из приватного архива.
Укажите абсолютные пути к существующим папкам и точное имя мастера без .mp4.

    python3 src/export_reels.py /private/archive short-JOB_ID-VIDEO_ID /private/exports

Нужны FFmpeg с libx264 и ffprobe. На выходе создаётся отдельный
`-reels.mp4` после проверки ID, SHA-256, потоков, длительности и полного
декодирования. Профиль — 1080×1920, 30 fps, H.264 progressive YUV420p
с закрытым GOP, AAC 48 кГц стерео до 128 кбит/с. Номинал 124 кбит/с оставляет запас. Проверяется измеренный битрейт до 128 000 бит/с включительно. В MP4 блок moov идёт
перед данными, edit list отсутствует. Существующий файл с тем же именем
останется на месте. Экспорт переносит существующую дорожку.

Для будущей интеграции Meta владелец подключает профессиональный аккаунт
через Unified Login и бизнес-портфель. Standard Access можно проверять
на собственном аккаунте с ролью в приложении. Планируйте отдельное решение
о публикации. Контейнер создаётся близко к времени выхода, поскольку
живет 24 часа. Поддерживается прямая передача файла через resumable upload
без публичной ссылки на Drive. Проверяйте требования к AI disclosure
и текущие лимиты перед запуском. Аккаунт и API не подключены.
[Unified Login](https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-unified-login/get-started) ·
[Публикация](https://developers.facebook.com/documentation/instagram-platform/content-publishing) ·
[Формат Reels](https://developers.facebook.com/documentation/instagram-platform/instagram-graph-api/reference/ig-user/media#reels-specs)

Для TikTok сохраните мастер и проверьте требования ручной загрузки в
интерфейсе аккаунта отдельно. Офлайн-профиль проверен для Reels.
