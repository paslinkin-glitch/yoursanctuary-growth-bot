# Yoursanctuary Growth

Автономный маркетинговый бот для **Yoursanctuary** — тихого пространства
https://yoursanctuary.ru. Проект полностью изолирован от боевого сайта:

- не читает и не изменяет <code>.digital-sanctuary-release</code>;
- не использует ключи Timeweb S3;
- не делает git push в репозиторий сайта;
- ищет Dribbble-референсы и генерирует кадры бесплатно, без ключей S3.

## Что умеет

1. **Посты раз в два дня**
   - активный день / день тишины определяется по календарной дате
     относительно опорной даты в state/growth.db;
   - в активный день русский пост выходит в Telegram в 21:00–22:59
     по Владивостоку;
   - ищет референсы на Dribbble по шести Dark Luxury-запросам;
   - DeepSeek жёстко фильтрует их (relevance >= 8/10) и составляет
     промт чистого кадра без текста, кнопок и чужих логотипов;
   - бесплатно генерирует фото через Pollinations.ai или видео-петлю
     через ffmpeg, с процедурным резервом при перегрузке;
   - DeepSeek пишет короткий нешаблонный текст на русском в эстетике
     Quiet Space: 3–5 строк, без восклицательных знаков, эмодзи и
     агрессивной рекламы;
   - публикует кадр с подписью через Telegram Bot API;
   - английский пост и медиафайл ставит в очередь state/growth.db
     и публикует в Reddit на следующее утро 05:00–06:59;
   - запоминает референс в SQLite, поэтому он больше не повторится.

2. **Двуязычный радар обсуждений**
   - каждые 2 часа проверяет r/insomnia, r/Anxiety, r/nosurf,
     r/Overthinking, r/digitalminimalism, r/rusAskReddit, r/Pikabu,
     r/askKafka, r/ru_Anime;
   - читает публичные RSS Habr Health, Psychologies, vc.ru, Habr News
     и ищет русские и английские ключевые слова о сне, тревоге,
     перегрузе, выгорании и усталости от телефона;
   - DeepSeek оценивает уместность от 0 до 10 и пишет ответ на языке
     ветки: английский для Reddit, русский для рунета;
   - если релевантность 7/10 или выше, админу приходит карточка с флагом
     языка, источником, русским резюме, ссылкой и ответом в pre-блоке;
   - английские ответы не содержат URL и домена: только мягкое
     упоминание Yoursanctuary, если оно уместно;
   - одна и та же ветка не приходит дважды.

Бот **не публикует комментарии автоматически**. Он присылает готовый ответ
админу, чтобы человек сам решил, уместен ли ответ в конкретной ветке. Это
сознательное ограничение: автоматический комментарий под чужим постом легко
выглядит спамом и может нарушать правила площадки.

## Структура

    yoursanctuary-growth/
      .env                 секреты, исключён из git
      .env.example         шаблон без секретов
      .gitignore
      requirements.txt     requests, python-dotenv, schedule, Pillow, imageio-ffmpeg, Playwright
      db.py                SQLite: посты, медиа, обсуждения
      config.py            чтение .env, общие настройки
      ai_client.py         DeepSeek API
      telegram_client.py   Telegram Bot API
      channel_poster.py    публикация постов и связка пайплайна
      dribbble_scout.py    поиск и жёсткий отбор Dribbble-референсов
      media_generator.py   Pollinations/процедурный кадр и видео-петля
      content_pipeline.py  русский + английский текст под один кадр
      reddit_poster.py     публикация в Reddit через cookies и Playwright
      export_reddit_session.py  локальный вход и загрузка cookies в Secret
      radar_worker.py      Reddit/RSS, оценка и карточки
      WELCOME_PINNED_POSTS.md  приветственные закреп-посты RU/EN
      main.py              запуск, расписание, команды /post и /radar
      start_bot.bat        установка окружения и живой запуск
      README.md
      state/growth.db      память бота между запусками (коммитится в GitHub)
      logs/bot.log         создаётся автоматически

## Быстрый старт

1. Откройте папку проекта.
2. Заполните <code>.env</code> тремя ключами (см. следующий раздел).
3. Дважды щёлкните <code>start_bot.bat</code>.

При первом запуске <code>start_bot.bat</code> создаст <code>.venv</code>,
установит зависимости и запустит бота в живом режиме.

Ручной вариант для Windows:

    py -3 -m venv .venv
    .venv\Scripts\python.exe -m pip install -r requirements.txt
    .venv\Scripts\python.exe main.py --dry-run
    .venv\Scripts\python.exe main.py --live

Если команда python уже доступна в PATH, можно использовать её вместо
полного пути к <code>.venv\Scripts\python.exe</code>.

## Ключи: подробная инструкция

Все три ключа вставляются в файл **yoursanctuary-growth\.env**. Не в
<code>.env.example</code>, не в <code>start_bot.bat</code> и не в код.
Файл <code>.env</code> уже существует и исключён из git.

### 1. DEEPSEEK_API_KEY

1. Откройте https://platform.deepseek.com/api_keys
2. Войдите в аккаунт.
3. Нажмите **Create API key** / **Создать ключ**.
4. Скопируйте ключ вида sk-... (он показывается один раз).
5. В <code>.env</code> замените строку:

       DEEPSEEK_API_KEY=

   на:

       DEEPSEEK_API_KEY=sk-ваш_ключ_без_пробелов

6. Убедитесь, что на балансе DeepSeek есть средства: без баланса API
   вернёт ошибку 402.

### 2. TG_BOT_TOKEN

1. Откройте Telegram и найдите **@BotFather**.
2. Отправьте /newbot.
3. Придумайте имя бота, например Yoursanctuary Growth.
4. Придумайте username, оканчивающийся на bot, например
   yoursanctuary_growth_bot.
5. BotFather пришлёт токен вида 123456789:AA...
6. Вставьте его в <code>.env</code>:

       TG_BOT_TOKEN=123456789:AA...

Не пересылайте токен никому. Если он попал в переписку — сделайте
/revoke у BotFather и вставьте новый.

### 3. TG_ADMIN_CHAT_ID

Это ваш **личный numeric id**, а не username и не id канала.

Самый простой способ:

1. Найдите в Telegram **@userinfobot** или **@getmyid_bot**.
2. Нажмите Start.
3. Бот покажет Id: 123456789.
4. Вставьте число в <code>.env</code>:

       TG_ADMIN_CHAT_ID=123456789

5. Обязательно напишите своему новому боту /start — иначе Telegram не
   разрешит боту первым написать вам.

### 4. TG_CHANNEL_ID

Уже заполнено:

    TG_CHANNEL_ID=@yoursanctuary_ru

Добавьте своего бота **администратором канала** с правом публикации
сообщений. Без этого sendPhoto вернёт ошибку chat not found или
not enough rights.

### Проверка, что ключи на месте

Запустите:

    .venv\Scripts\python.exe -c "from config import load_env, env; load_env(); print('DeepSeek:', bool(env('DEEPSEEK_API_KEY'))); print('Telegram:', bool(env('TG_BOT_TOKEN'))); print('Admin:', bool(env('TG_ADMIN_CHAT_ID')))"

Команда не печатает сами секреты, только True/False.

## Предпросмотр без отправки

    .venv\Scripts\python.exe main.py --dry-run

Режим:

- ничего не отправляет в Telegram;
- не изменяет state/growth.db;
- показывает два поста: кадр, тему, текст и источник текста;
- показывает две карточки обсуждений с готовыми ответами;
- для нового Dribbble-пайплайна используйте отдельный
  <code>--cloud-preview</code>: он ищет референс, генерирует кадр и
  печатает промт, русский и английский тексты, но ничего не публикует;
- в GitHub Actions включите <code>preview_only=true</code> — тот же
  безопасный тест без публикации и без изменения state/growth.db;
- если DeepSeek ещё не настроен, тексты собирает локальный резервный
  редактор, а в консоли будет честная пометка об этом;
- если Reddit недоступен из вашей сети, в предпросмотре появятся две
  демонстрационные карточки с пометкой «ДЕМО-ПРИМЕР». В живом режиме
  демо-карточки никогда не отправляются.

## Живой режим

    .venv\Scripts\python.exe main.py --live

или двойной щелчок по <code>start_bot.bat</code>.

Что происходит:

- бот проверяет токен, канал и права администратора;
- отправляет админу сообщение о запуске;
- в 21:30 и 23:30 публикует посты;
- каждые 2 часа запускает радар;
- слушает команды в личке.

Если в вашей сети api.telegram.org недоступен (таймаут соединения),
запускайте бота на VPS, через VPN или укажите в .env адрес локального
Bot API-прокси в TG_API_BASE_URL. Сам бот использует стандартный Bot API
и не обходит блокировки.

### Команды

- /post — сразу сгенерировать и опубликовать пост в канал (для теста);
- /radar — проверить обсуждения прямо сейчас;
- /status — статистика;
- /help — справка.

Команды принимаются только от TG_ADMIN_CHAT_ID. Остальные игнорируются.

## Облачный режим GitHub Actions 24/7

Проект может работать полностью в GitHub Actions, без включённого
компьютера и без локального VPN:

- workflow: <code>.github/workflows/sanctuary-bot.yml</code>;
- активный день / день тишины раз в два дня по Владивостоку;
- радар в активный день каждые 2 часа с 10:00 до 22:00;
- Telegram-пост в активный день в 21:15 с retry в 22:15;
- Reddit-пост на следующее утро в 05:15 с retry в 06:15;
- ручной запуск через <code>workflow_dispatch</code> с параметрами
  <code>force_post</code> и <code>preview_only</code>;
- база <code>state/growth.db</code> коммитится обратно в приватный
  репозиторий с сообщением <code>[skip ci]</code>;
- секреты хранятся только в GitHub Secrets, не в репозитории.

Локальный облачный проход:

    .venv\Scripts\python.exe main.py --cloud-tick

Принудительная публикация работает всегда, даже в день тишины:

    .venv\Scripts\python.exe main.py --cloud-tick --force-post

Cron в workflow:

- <code>15 */2 * * *</code> — дневной радар, Reddit-retry в 06:15,
  воскресный отчёт в 12:15;
- <code>15 11 * * *</code> — Telegram в 21:15;
- <code>15 19 * * *</code> — Reddit в 05:15.

Повторные проходы безопасны: SQLite не даст опубликовать один и тот же
слот дважды, а Reddit-очередь имеет статус и очищается после отправки.

### Ритм и отчёты

- Опорная дата хранится в meta как rhythm_anchor_date. Чётный день от
  неё — активный, нечётный — день тишины.
- В активный день: радар 10:00–22:00, Telegram 21:00–22:59.
- На следующее утро 05:00–06:59: публикация английского поста из очереди.
- После утреннего Reddit-поста начинается день тишины: радар и новые
  посты не запускаются. force_post работает всегда.
- Воскресенье 12:00–13:59: короткий отчёт в личку админу.
- Админу приходят только critical-alerts, воскресный отчёт и карточки
  радара. Рутинных отчётов о каждом посте нет.
- Медиа очереди хранится BLOB в state/growth.db только до утренней
  публикации, затем очищается и база сжимается VACUUM. В репозиторий
  не коммитятся тяжёлые медиафайлы.

## Как работает Dribbble → Dark Luxury кадр

1. <code>dribbble_scout.py</code> ищет работы по шести запросам:
   dark luxury mobile app, minimalist dark glassmorphism, meditation
   sleep dark ui, ambient calm dark interface, tactile dark minimal,
   warm glow dark aesthetic.
2. Dribbble закрывает прямой поиск AWS WAF для серверных IP (HTTP 202).
   Бот пробует прямой поиск, а затем берёт публичный индекс Bing Images
   по запросу dribbble + эстетика. Это реальные ссылки и ID Dribbble,
   просто найденные через индекс, когда WAF не пускает напрямую.
3. Для каждого кандидата скачивается превью и считается объективная
   палитра, средняя яркость и доля глубоких теней. Светлые кадры
   отбрасываются до обращения к модели.
4. DeepSeek получает название, описание, палитру, яркость и долю теней.
   Порог принятия — relevance >= 8/10. Строго отклоняются crypto,
   trading, finance, wallet, корпоративные лендинги, таблицы, дашборды,
   кислотный неон, 3D-персонажи и рекламные баннеры. DeepSeek также
   составляет английский промт кадра и negative_prompt.
5. ID, ссылка, палитра, оценка, рецепт света и промт сохраняются в
   <code>state/growth.db</code>. Использованный референс больше не
   берётся.
6. <code>media_generator.py</code> генерирует кадр через бесплатный
   Pollinations.ai (flux, без ключа и карты). У бесплатного тарифа лимит
   примерно один кадр в 45 секунд: бот ждёт и повторяет запрос, а при
   перегрузке сервера переходит на локальную процедурную тёмную
   композицию. Публикация не срывается.
7. Форматы чередуются: фото 1080x1920 → видео-петля 6 секунд → фото.
   Видео делается бесплатной плавной анимацией кадра через ffmpeg из
   пакета imageio-ffmpeg. Hugging Face Inference API не используется,
   чтобы не добавлять обязательный токен и не зависеть от его лимитов.

Старый каталог обложек сайта остаётся только как резервный режим
локального <code>--dry-run</code>; облачная и живая публикация идут через
Dribbble + Dark Luxury.

Тестовый облачный прогон без публикации:

    .venv\Scripts\python.exe main.py --cloud-preview

В GitHub Actions для этого есть input <code>preview_only=true</code>.

## Двуязычный пост: Telegram + Reddit

Под каждый кадр DeepSeek пишет два самостоятельных текста, не переводы:

- русский, 3–5 строк, до 800 символов, ссылка
  https://yoursanctuary.ru/?utm_source=telegram&utm_medium=channel —
  для @yoursanctuary_ru;
- английский заголовок и 3–5 коротких абзацев, ссылка
  https://yoursanctuary.ru/?utm_source=reddit&utm_medium=post —
  для личного сабреддита.

Русский текст публикуется в Telegram как подпись к медиа. Английский
заголовок и медиа публикуются в Reddit через браузерную сессию обычного
браузера: Playwright подставляет cookies из REDDIT_SESSION_JSON. Ключи
REDDIT_CLIENT_ID и REDDIT_CLIENT_SECRET больше не нужны.

Так как Reddit не принимает отдельное поле body для image/video-поста,
английский текст публикуется первым комментарием автора под постом.
Заголовок, кадр и ссылка остаются в самом посте.

Если сессия не задана или устарела, бот не падает: русский пост выходит
в Telegram, а в лог пишется:

    CLOUD_REDDIT_SKIPPED reason=missing_secrets

При истёкшей сессии в личку админу приходит: «Пора обновить сессию Reddit».

### Вход в Reddit и секреты

Запустите на своём компьютере:

    .venv\Scripts\python.exe export_reddit_session.py

Откроется обычное окно браузера. Войдите в Reddit руками. После входа
вернитесь в консоль и укажите сабреддит (Enter — личный профиль
u_ваш_ник). Скрипт сохранит cookies в GitHub Secret REDDIT_SESSION_JSON
и имя в REDDIT_TARGET_SUBREDDIT. Значения cookies не печатаются.

В тестовом браузере Google-вход Reddit может быть отклонён
(«This browser or app may not be secure»). Используйте пароль Reddit или
«Email me a one-time link». Reddit также может показать проверку
«Prove your humanity» — её нужно пройти руками.

Если Reddit блокирует прямой IP («You've been blocked by network
security»), включите системный VPN или запустите:

    .venv\Scripts\python.exe export_reddit_session.py --proxy http://host:port

В GitHub Secrets должны быть:

- REDDIT_SESSION_JSON — JSON browser storage_state;
- REDDIT_TARGET_SUBREDDIT — имя сабреддита без r/;
- PROXY_URL — необязательно, если Reddit блокирует GitHub Actions IP.

Проверить имена секретов:

    gh secret list -R paslinkin-glitch/yoursanctuary-growth-bot

### Приветственные закреп-посты

Готовые тексты для первого заполнения канала и сабреддита лежат в
<code>WELCOME_PINNED_POSTS.md</code>. Бот не закрепляет их автоматически:
опубликуйте и закрепите вручную.

## Как работает двуязычный радар

1. Английские сабреддиты: r/insomnia, r/Anxiety, r/nosurf,
   r/Overthinking, r/digitalminimalism. Ключевые слова: can't sleep,
   racing thoughts, overstimulated, doomscrolling, burnout, quiet space
   и близкие варианты.
2. Русские площадки: r/rusAskReddit, r/Pikabu, r/askKafka, r/ru_Anime
   и публичные RSS Habr Health, Psychologies, vc.ru, Habr News.
3. Чтение идёт через публичные Arctic Shift JSON, Reddit JSON и RSS.
   PROXY_URL применяется ко всем этим источникам. PRAW и клиентские
   ключи Reddit больше не используются.
4. Пост должен быть свежим (RADAR_MAX_AGE_HOURS, по умолчанию 96 ч),
   с личным опытом и совпадением по ключевым словам. Новости и общие
   статьи без личного опыта DeepSeek отклоняет.
5. DeepSeek ставит оценку 0–10 и пишет русское summary_ru плюс ответ
   на языке ветки. Порог — 7/10.
6. В личку админу уходит не более 4 лучших карточек за проход, максимум
   RADAR_MAX_PER_LANGUAGE (по умолчанию 2) на язык:
   флаг языка, источник, оценка, краткое русское резюме, прямая ссылка
   и готовый ответ в блоке pre для копирования.
7. Все ID сохраняются в state/growth.db. Повторов нет.

Для английских веток бот строго не вставляет URL и домен в текст ответа:
только мягкое упоминание Yoursanctuary, если оно органично. Это защита
нового аккаунта от спам-фильтра Reddit. Для русских веток ответы тоже
без активных ссылок и без восклицательных знаков.

**Автокомментирования нет.** Радар только присылает карточки, решение
и публикацию делает человек.

### Если Reddit отвечает 403

Reddit часто блокирует облачные IP. Скаут последовательно пробует
Arctic Shift, публичный Reddit JSON и RSS; при необходимости задайте
PROXY_URL в GitHub Secrets. Ошибка одного источника не роняет весь
проход. В логе будет строка вида r/rusAskReddit: 403 Client Error.

Можно добавить свои русскоязычные RSS в RADAR_RSS_FEEDS через запятую.
Ленты должны отдавать RSS 2.0 или Atom.

## База данных

state/growth.db создаётся автоматически. Таблицы:

- posts — история публикаций и слоты Telegram 21:00;
- media_usage — каждая использованная обложка/референс;
- dribbble_references — ID, ссылки, палитра, оценки и промты Dribbble;
- generated_media — фото/видео, провайдер, промт и привязка к посту;
- bilingual_posts — RU/EN-тексты, Telegram message id и Reddit URL;
- reddit_queue — английский пост + временный медиа-BLOB до утра;
- discussions — найденные ветки, оценки, статусы, готовые ответы;
- meta — служебные данные, включая offset Telegram.

SQLite работает в режиме WAL и переживает перезапуск. Удалять базу без
необходимости не стоит: вместе с ней сбросится защита от повторов.

## Безопасность

- <code>.env</code> уже в <code>.gitignore</code>; не добавляйте его в git.
- Токены никогда не выводятся в лог и не попадают в тексты постов.
- Бот не использует ключи Timeweb и не обращается к боевому репозиторию.
- Проект лежит отдельно от <code>.digital-sanctuary-release</code>.
- Перед передачей папки другому человеку удалите <code>.env</code>,
  state/growth.db и logs/.

## Возможные ошибки

**python не является внутренней или внешней командой**
Используйте <code>.venv\Scripts\python.exe</code> или
<code>start_bot.bat</code>. На этой машине Python не прописан в PATH,
поэтому батник сам находит интерпретатор и создаёт <code>.venv</code>.

**DeepSeek 401**
Ключ неверный или отозван. Создайте новый на platform.deepseek.com.

**DeepSeek 402**
Пополните баланс DeepSeek.

**Telegram 403 / bot is not a member of the channel**
Добавьте бота администратором канала @yoursanctuary_ru с правом публикации.

**Telegram 400 chat not found**
Проверьте TG_ADMIN_CHAT_ID: это число, а не @username. Напишите боту
/start.

**Conflict: terminated by other getUpdates request**
Запущено два экземпляра бота с одним токеном. Остановите лишний.

**Каталог не загрузился**
Бот использует шесть резервных публичных обложек и пишет предупреждение.
Проверьте интернет и доступность yoursanctuary.ru.

## Ограничения

- Reddit может быть недоступен без VPN/прокси; RSS-часть продолжает
  работать.
- Бот не публикует ответы на Reddit автоматически.
- Telegram-канал должен быть публичным или бот должен быть его
  администратором.
- Для работы DeepSeek нужен действующий ключ и баланс.
