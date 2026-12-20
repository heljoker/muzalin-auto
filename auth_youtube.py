# Разовый скрипт: получает refresh token для загрузки видео на канал.
# Запускать на своём компьютере. Файл client_secret.json должен лежать рядом.
from google_auth_oauthlib.flow import InstalledAppFlow

# Один доступ покрывает загрузку, смену приватности и удаление своих видео
SCOPES = ['https://www.googleapis.com/auth/youtube']

flow = InstalledAppFlow.from_client_secrets_file('client_secret.json', SCOPES)
# access_type=offline и prompt=consent нужны, чтобы Google выдал refresh token
creds = flow.run_local_server(port=0, access_type='offline', prompt='consent')

print('---- Скопируйте эти три значения в GitHub Secrets ----')
print('YT_CLIENT_ID=', creds.client_id)
print('YT_CLIENT_SECRET=', creds.client_secret)
print('YT_REFRESH_TOKEN=', creds.refresh_token)

