"""User-facing API error messages in Kazakh, Russian and English.

The browser sends «X-Lang: kk|ru|en»; a middleware in app.py stores it in a context variable for
the request, and tr() picks the message. Russian is the fallback (also for Accept-Language)."""
import contextvars

LANGS = ("kk", "ru", "en")
LANG = contextvars.ContextVar("khalen_lang", default="ru")

MESSAGES = {
    "nick_format": {
        "kk": "Ник: 3–32 таңба — әріптер (латын, кирилл, қазақ), цифрлар, бос орын, дефис, нүкте немесе астын сызу",
        "ru": "Ник: 3–32 символа — буквы (латиница, кириллица, казахские), цифры, пробел, дефис, точка или подчёркивание",
        "en": "Nickname: 3–32 characters — letters (Latin, Cyrillic, Kazakh), digits, space, hyphen, dot or underscore",
    },
    "nick_letter": {
        "kk": "Никте кемінде бір әріп болуы керек",
        "ru": "Ник должен содержать хотя бы одну букву",
        "en": "The nickname must contain at least one letter",
    },
    "nick_iin": {
        "kk": "Ник ЖСН-ге немесе телефон нөміріне ұқсайды — ұзын нөмірлері жоқ бүркеншік ат ойлап табыңыз",
        "ru": "Ник похож на ИИН или номер телефона — придумайте псевдоним без длинных номеров",
        "en": "The nickname looks like an IIN or a phone number — choose a pseudonym without long numbers",
    },
    "nick_email": {
        "kk": "Ник e-mail-ге немесе сайт мекенжайына ұқсайды — басқасын ойлап табыңыз",
        "ru": "Ник похож на e-mail или адрес сайта — придумайте другой",
        "en": "The nickname looks like an e-mail or a website address — choose another one",
    },
    "nick_pii": {
        "kk": "Ник дербес деректерге (Т.А.Ә., мекенжай, нөмір) ұқсайды — бүркеншік ат ойлап табыңыз",
        "ru": "Ник похож на персональные данные (ФИО, адрес, номер) — придумайте псевдоним",
        "en": "The nickname looks like personal data (name, address, number) — choose a pseudonym",
    },
    "nick_reserved": {
        "kk": "Бұл никнейм брондалған",
        "ru": "Этот никнейм зарезервирован",
        "en": "This nickname is reserved",
    },
    "sleep_mode": {
        "kk": "Платформа техникалық қызмет көрсетуде — уақытша қолжетімсіз",
        "ru": "Платформа на техническом обслуживании — временно недоступна",
        "en": "The platform is under maintenance — temporarily unavailable",
    },
    "login_format": {
        "kk": "Логин: 3–32 таңба, латын әріптері, цифрлар және _ . -",
        "ru": "Логин: 3–32 символа, латиница, цифры и _ . -",
        "en": "Username: 3–32 characters, Latin letters, digits and _ . -",
    },
    "login_reserved": {
        "kk": "Бұл логин брондалған — басқасын таңдаңыз",
        "ru": "Этот логин зарезервирован — выберите другой",
        "en": "This username is reserved — choose another one",
    },
    "pw_short": {
        "kk": "Құпиясөз кемінде 6 таңбадан тұруы керек",
        "ru": "Пароль должен быть не короче 6 символов",
        "en": "The password must be at least 6 characters long",
    },
    "pw_long": {
        "kk": "Құпиясөз тым ұзын (ең көбі 72 байт)",
        "ru": "Пароль слишком длинный (максимум 72 байта)",
        "en": "The password is too long (72 bytes maximum)",
    },
    "pw_weak": {
        "kk": "Құпиясөз тым қарапайым — басқасын ойлап табыңыз",
        "ru": "Пароль слишком простой — придумайте другой",
        "en": "The password is too simple — choose another one",
    },
    "auth_required": {"kk": "Кіру қажет", "ru": "Требуется вход", "en": "Sign-in required"},
    "session_invalid": {
        "kk": "Сессия жарамсыз, қайта кіріңіз",
        "ru": "Сессия недействительна, войдите снова",
        "en": "The session is invalid, please sign in again",
    },
    "user_not_found": {"kk": "Пайдаланушы табылмады", "ru": "Пользователь не найден", "en": "User not found"},
    "consent_required": {
        "kk": "Пайдаланушы келісімін қабылдап, Құпиялылық саясатына сәйкес келісім беру қажет",
        "ru": "Необходимо принять Пользовательское соглашение и дать согласие в соответствии с Политикой конфиденциальности",
        "en": "You must accept the Terms of Use and give consent in accordance with the Privacy Policy",
    },
    "login_taken": {"kk": "Бұл логин бос емес", "ru": "Этот логин уже занят", "en": "This username is already taken"},
    "bad_credentials": {
        "kk": "Логин немесе құпиясөз қате",
        "ru": "Неверный логин или пароль",
        "en": "Incorrect username or password",
    },
    "admin_nick_locked": {
        "kk": "Әкімшінің никнеймін өзгертуге болмайды",
        "ru": "Никнейм администратора нельзя изменить",
        "en": "The administrator’s nickname cannot be changed",
    },
    "nick_cooldown": {
        "kk": "Никті 5 минутта бір реттен жиі өзгертуге болмайды. {minutes} мин кейін қайталаңыз.",
        "ru": "Ник можно менять не чаще раза в 5 минут. Попробуйте через {minutes} мин.",
        "en": "The nickname can be changed no more than once every 5 minutes. Try again in {minutes} min.",
    },
    "nick_taken": {"kk": "Бұл никнейм бос емес", "ru": "Этот никнейм уже занят", "en": "This nickname is already taken"},
    "victory_consent": {
        "kk": "Дербес деректердің жоқ екенін және жариялауға келісіміңізді растаңыз",
        "ru": "Подтвердите отсутствие персональных данных и согласие на публикацию",
        "en": "Please confirm that there is no personal data and that you consent to publication",
    },
    "victory_limit": {
        "kk": "Тәулігіне {n} жеңістен артық жариялауға болмайды",
        "ru": "Можно публиковать не больше {n} побед в сутки",
        "en": "You can publish no more than {n} victories per day",
    },
    "unknown_event": {"kk": "Белгісіз оқиға", "ru": "Неизвестное событие", "en": "Unknown event"},
    "arnur_contact_required": {
        "kk": "Жарияланымды бағалау үшін жүйеге кіріп, профильде Email немесе Telegram-ды растаңыз",
        "ru": "Войдите и подтвердите Email или Telegram в профиле, чтобы оценить публикацию",
        "en": "Sign in and confirm your Email or Telegram in your profile to rate this post",
    },
    "support_contact_required": {
        "kk": "Khalen-ге жазу үшін жүйеге кіріп, профильде Email немесе Telegram-ды растаңыз",
        "ru": "Войдите и подтвердите Email или Telegram в профиле, чтобы написать Khalen",
        "en": "Sign in and confirm your Email or Telegram in your profile to write to Khalen",
    },
    "support_rate_limited": {
        "kk": "Хабарлама тым жиі: 10 минутта {n} хабарламадан артық емес. Кейінірек қайталаңыз",
        "ru": "Слишком часто: не более {n} сообщений за 10 минут. Попробуйте позже",
        "en": "Too many messages: no more than {n} per 10 minutes. Please try again later",
    },
    "support_empty": {"kk": "Хабарлама бос", "ru": "Сообщение пустое", "en": "The message is empty"},
    "admin_test_limited": {
        "kk": "Сынақ хабарламалары тым жиі: 10 минутта 10-нан артық емес",
        "ru": "Слишком часто: не более 10 тестовых уведомлений за 10 минут",
        "en": "Too many test notifications: no more than 10 per 10 minutes",
    },
    "support_admin_panel": {
        "kk": "Әкімші өтініштерге ME панелінде жауап береді",
        "ru": "Администратор отвечает на обращения в панели ME",
        "en": "The administrator answers requests in the ME panel",
    },
    "support_thread_not_found": {"kk": "Диалог табылмады", "ru": "Диалог не найден", "en": "Conversation not found"},
    "admin_delete_forbidden": {
        "kk": "Әкімшінің есептік жазбасы жоюдан қорғалған",
        "ru": "Учётная запись администратора защищена от удаления",
        "en": "The administrator account is protected from deletion",
    },    "admin_only": {
        "kk": "Тек әкімшіге қолжетімді",
        "ru": "Доступ только для администратора",
        "en": "Administrator access only",
    },
    "victory_not_found": {"kk": "Жарияланым табылмады", "ru": "Публикация не найдена", "en": "Post not found"},
    "arnur_not_found": {"kk": "Жазба табылмады", "ru": "Запись не найдена", "en": "Post not found"},
    "arnur_empty": {"kk": "Жазба мәтіні бос", "ru": "Текст записи пуст", "en": "The post text is empty"},
    # ---- SOS: Paws
    "sos_region": {"kk": "Аймақты тізімнен таңдаңыз", "ru": "Выберите регион из списка", "en": "Choose a region from the list"},
    "sos_category": {"kk": "Санатты таңдаңыз", "ru": "Выберите категорию", "en": "Choose a category"},
    "sos_consent": {
        "kk": "Деректерді өңдеуге келісіміңізді растаңыз",
        "ru": "Подтвердите согласие на обработку данных",
        "en": "Please confirm your consent to data processing",
    },
    "sos_contact": {
        "kk": "Байланыс: телефон, Telegram @username немесе e-mail көрсетіңіз",
        "ru": "Контакт: укажите телефон, Telegram @username или e-mail",
        "en": "Contact: enter a phone number, Telegram @username or e-mail",
    },
    "sos_limit": {
        "kk": "Бүгінгі SOS-сигналдар лимиті таусылды (тәулігіне {n}-тен артық емес). Жағдай шұғыл болса, тікелей жазыңыз: t.me/khalen_kk",
        "ru": "Лимит SOS-сигналов на сегодня исчерпан (не более {n} в сутки). Если ситуация экстренная, напишите напрямую: t.me/khalen_kk",
        "en": "Today's SOS alert limit has been reached (no more than {n} per day). If it is an emergency, write directly: t.me/khalen_kk",
    },
    "sos_contact_required": {
        "kk": "SOS-сигнал жариялау үшін профильде e-mail немесе Telegram-ды растаңыз — бұл спамнан қорғайды",
        "ru": "Чтобы опубликовать SOS-сигнал, подтвердите e-mail или Telegram в профиле — это защита от спама",
        "en": "To publish an SOS alert, confirm your e-mail or Telegram in your profile — this protects against spam",
    },
    "sos_photo_count": {
        "kk": "Бір сигналға {n} фотодан артық тіркеуге болмайды",
        "ru": "К сигналу можно прикрепить не больше {n} фото",
        "en": "You can attach no more than {n} photos to an alert",
    },
    "sos_photo_big": {
        "kk": "Фото тым үлкен (ең көбі 2 МБ және 25 мегапиксель)",
        "ru": "Фото слишком большое (не больше 2 МБ и 25 мегапикселей)",
        "en": "The photo is too large (2 MB and 25 megapixels maximum)",
    },
    "sos_photo_type": {
        "kk": "Тек JPEG, PNG немесе WebP фотоларын жүктеуге болады",
        "ru": "Можно загружать только фото JPEG, PNG или WebP",
        "en": "Only JPEG, PNG or WebP photos can be uploaded",
    },
    "sos_photo_invalid": {
        "kk": "Фотоны оқу мүмкін болмады — басқа файлды таңдаңыз",
        "ru": "Не удалось прочитать фото — выберите другой файл",
        "en": "The photo could not be read — please choose another file",
    },
    "sos_not_found": {"kk": "Жазба табылмады", "ru": "Запись не найдена", "en": "Record not found"},
    "consent_gate": {
        "kk": "Жалғастыру үшін сервистің өзекті шарттарын растаңыз (Профиль → «Сервис шарттарын растаңыз»)",
        "ru": "Чтобы продолжить, подтвердите актуальные условия сервиса (Профиль → «Подтвердите условия сервиса»)",
        "en": "To continue, please accept the current terms of service (Profile → “Confirm the terms of service”)",
    },
    "verify_needed": {
        "kk": "Авторизациядан өтіп, Email немесе Telegram-ды растау қажет",
        "ru": "Нужно авторизоваться и подтвердить Email или Telegram",
        "en": "Please sign in and confirm your e-mail or Telegram",
    },
    "sos_volunteer_only": {
        "kk": "Сигналдарды фото-есеппен тек жазылған еріктілер мен тексерілген баспаналар жаба алады (сол Email немесе Telegram арқылы SOS таратылымына жазылыңыз)",
        "ru": "Закрывать сигналы фото-отчётом могут только подписанные волонтёры и проверенные приюты (подпишитесь на рассылку SOS с тем же Email или Telegram)",
        "en": "Only subscribed volunteers and verified shelters can close alerts with a photo report (subscribe to SOS alerts with the same e-mail or Telegram)",
    },
    "verify_limit": {
        "kk": "Кодтар тым жиі сұралды — 10 минуттан кейін қайталаңыз",
        "ru": "Слишком много запросов кода — повторите через 10 минут",
        "en": "Too many code requests — please try again in 10 minutes",
    },
    "verify_send_failed": {
        "kk": "Хатты жіберу мүмкін болмады — кейінірек қайталаңыз",
        "ru": "Не удалось отправить письмо — попробуйте позже",
        "en": "The e-mail could not be sent — please try again later",
    },
    "verify_expired": {
        "kk": "Код ескірді немесе сұралмаған — жаңасын алыңыз",
        "ru": "Код устарел или не запрашивался — получите новый",
        "en": "The code has expired or was not requested — please get a new one",
    },
    "verify_tries": {
        "kk": "Қате әрекеттер тым көп — жаңа код сұраңыз",
        "ru": "Слишком много неверных попыток — запросите новый код",
        "en": "Too many wrong attempts — please request a new code",
    },
    "contact_taken_email": {
        "kk": "Бұл Email басқа аккаунтқа байланыстырылған",
        "ru": "Этот Email уже привязан к другому аккаунту",
        "en": "This e-mail is already linked to another account",
    },
    "contact_taken_telegram": {
        "kk": "Бұл Telegram басқа аккаунтқа байланыстырылған",
        "ru": "Этот Telegram уже привязан к другому аккаунту",
        "en": "This Telegram is already linked to another account",
    },
    "account_banned": {
        "kk": "khalen сіздің аккаунтыңызды бұғаттады. Себебі: {reason}. Күні: {date}. Шағымдану: t.me/khalen_kk",
        "ru": "khalen заблокировал ваш аккаунт. Причина: {reason}. Дата: {date}. Обжалование: t.me/khalen_kk",
        "en": "khalen blocked your account. Reason: {reason}. Date: {date}. Appeal: t.me/khalen_kk",
    },
    "ban_protected": {
        "kk": "Әкімшінің есептік жазбасын бұғаттауға болмайды.",
        "ru": "Учётную запись администратора заблокировать нельзя.",
        "en": "The administrator account cannot be blocked.",
    },
    "ban_reason_len": {
        "kk": "Бұғаттау себебін 3-тен 300 таңбаға дейін көрсетіңіз.",
        "ru": "Укажите причину блокировки: от 3 до 300 символов.",
        "en": "Give a blocking reason of 3 to 300 characters.",
    },
    "not_banned": {
        "kk": "Бұл аккаунт бұғатталмаған.",
        "ru": "Этот аккаунт не заблокирован.",
        "en": "This account is not blocked.",
    },
    "bad_status": {
        "kk": "Сүзгі мәні жарамсыз.",
        "ru": "Недопустимое значение фильтра.",
        "en": "Invalid filter value.",
    },
    "content_rejected_sos": {
        "kk": "Хабарландыру жарияланбады: автоматты тексеру оны спам немесе жануарларға көмекке қатысы жоқ мәтін деп таныды. "
              "Бұл шешімді ЖИ автоматты түрде қабылдады — адамның қайта қарауын t.me/khalen_kk арқылы сұрай аласыз.",
        "ru": "Объявление не опубликовано: автоматическая проверка распознала его как спам или текст, не относящийся к "
              "помощи животным. Решение принято ИИ автоматически — пересмотр человеком можно запросить в t.me/khalen_kk.",
        "en": "The alert was not published: the automatic check found it to be spam or not about helping an animal. "
              "This decision was made automatically by AI — you can ask for a human review at t.me/khalen_kk.",
    },
    "content_rejected_victories": {
        "kk": "Оқиға жарияланбады: автоматты тексеру оны спам немесе ӘРПК бойынша өтінішке, шағымға не сотқа қатысы жоқ "
              "мәтін деп таныды. Бұл шешімді ЖИ автоматты түрде қабылдады — адамның қайта қарауын t.me/khalen_kk арқылы сұрай аласыз.",
        "ru": "История не опубликована: автоматическая проверка распознала её как спам или текст, не относящийся к "
              "обращению, жалобе или суду по АППК. Решение принято ИИ автоматически — пересмотр человеком можно "
              "запросить в t.me/khalen_kk.",
        "en": "The story was not published: the automatic check found it to be spam or not about an appeal, complaint or "
              "court case under the APPC. This decision was made automatically by AI — you can ask for a human review at "
              "t.me/khalen_kk.",
    },
    "content_pending": {
        "kk": "Жарияланым тексеруге жіберілді және одан кейін пайда болады.",
        "ru": "Публикация отправлена на проверку и появится после неё.",
        "en": "Your post was sent for review and will appear after it.",
    },
    "reset_not_found": {
        "kk": "Мұндай расталған e-mail-ы бар аккаунт табылмады. Мекенжайды тексеріңіз немесе Google арқылы кіріп көріңіз.",
        "ru": "Аккаунт с таким подтверждённым e-mail не найден. Проверьте адрес или попробуйте войти через Google.",
        "en": "No account with this confirmed e-mail was found. Check the address or try signing in with Google.",
    },
    "reset_link_bad": {
        "kk": "Құпиясөзді ауыстыру сілтемесі жарамсыз немесе мерзімі өткен. Жаңа сілтеме сұраңыз.",
        "ru": "Ссылка для смены пароля недействительна или устарела. Запросите новую ссылку.",
        "en": "The password reset link is invalid or has expired. Please request a new link.",
    },
    "reset_cooldown": {
        "kk": "Сілтеме жуырда жіберілді. Жаңасын {t} кейін сұрауға болады.",
        "ru": "Ссылка уже отправлена недавно. Новую можно запросить через {t}.",
        "en": "A link was sent recently. You can ask for a new one in {t}.",
    },
    "analysis_running": {
        "kk": "Алдыңғы сұрауыңыз әлі өңделуде — оның нәтижесін күтіңіз. Жаңа талдауды ағымдағысы аяқталғаннан кейін "
              "бастауға болады.",
        "ru": "Ваш предыдущий запрос ещё обрабатывается — дождитесь его результата. Новый разбор можно запустить после "
              "завершения текущего.",
        "en": "Your previous request is still being processed — please wait for its result. A new analysis can be "
              "started once the current one finishes.",
    },
    "ai_limit": {
        "kk": "Бүгінгі ЖИ-талдаулар лимиті ({n}) таусылды — ертең қайталап көріңіз",
        "ru": "Дневной лимит ИИ-разборов ({n}) исчерпан — повторите завтра",
        "en": "Today’s AI analysis limit ({n}) is used up — please try again tomorrow",
    },
    "ai_unavailable": {
        "kk": "ЖИ-талдағыш уақытша қолжетімсіз: тілдік модель серверлері қазір шамадан тыс жүктелген. Біз ЖИ жауабын "
              "үлгілік дайындамалармен алмастырмаймыз — 1–2 минуттан кейін қайталап көріңіз. Күндік лимитіңізден сұрау "
              "шегерілген жоқ.",
        "ru": "ИИ-анализатор временно недоступен: серверы языковой модели сейчас перегружены. Мы не подменяем ответ ИИ "
              "шаблонными заготовками — пожалуйста, повторите попытку через 1–2 минуты. Запрос из вашего дневного лимита "
              "не списан.",
        "en": "The AI analyzer is temporarily unavailable: the language model servers are currently overloaded. We do not "
              "replace AI analysis with static templates — please try again in 1–2 minutes. Your daily request limit has "
              "not been charged.",
    },
    "reg_contact_required": {
        "kk": "Тіркелу үшін e-mail-ды (6 санды код) немесе Telegram-ды (бот арқылы) растау керек",
        "ru": "Для регистрации нужно подтвердить e-mail (6-значный код) или Telegram (через бота)",
        "en": "To sign up, please confirm an e-mail (6-digit code) or Telegram (via the bot)",
    },
    "bad_request": {
        "kk": "Сұрау дұрыс толтырылмаған — өрістерді тексеріп, қайталап көріңіз",
        "ru": "Запрос заполнен неверно — проверьте поля и попробуйте снова",
        "en": "The request is not filled in correctly — check the fields and try again",
    },
    "server_error": {
        "kk": "Серверде күтпеген қате орын алды. Сәлден соң қайталап көріңіз",
        "ru": "На сервере произошла непредвиденная ошибка. Попробуйте ещё раз чуть позже",
        "en": "An unexpected server error occurred. Please try again a little later",
    },
    "csrf": {
        "kk": "Сұрау басқа сайттан жіберілген — қауіпсіздік үшін ол қабылданбады",
        "ru": "Запрос отправлен с другого сайта и отклонён в целях безопасности",
        "en": "The request was sent from another site and was refused for security reasons",
    },
    "law_out_of_scope": {
        "kk": "«Khalen K Жауаптарды ЖИ-талдағышы» тек мемлекеттік органдар мен әкімдіктердің бюрократиялық жауаптарына ҚР ӘРПК "
              "бойынша шағым жасауға көмектеседі, сондықтан бейінді адвокатқа немесе заң кеңесшісіне жүгінуді ұсынамыз.",
        "ru": "«ИИ-анализатор отписок Khalen K» помогает исключительно обжаловать бюрократические отписки госорганов и акиматов "
              "по АППК РК, поэтому рекомендуем обратиться к профильному адвокату или юридическому консультанту.",
        "en": "The Khalen K AI Response Analyzer only helps to appeal bureaucratic brush-off replies of state bodies and akimats "
              "under the APPC of the RK, so we recommend contacting a specialised advocate or legal consultant.",
    },
    "scope_area_criminal": {
        "kk": "Сіздің сұрағыңыз қылмыстық құқыққа жатады (қылмыстар, алаяқтық, ұрлық — ҚР ҚК мен ҚПК).",
        "ru": "Ваш вопрос относится к уголовному праву (преступления, мошенничество, кражи — УК и УПК РК).",
        "en": "Your question concerns criminal law (crimes, fraud, theft — the Criminal Code and the CPC of the RK).",
    },
    "scope_area_labour": {
        "kk": "Сіздің сұрағыңыз еңбек дауларына жатады (жұмыстан шығару, жалақы, жұмыс берушімен қатынас — ҚР ЕК).",
        "ru": "Ваш вопрос относится к трудовым спорам (увольнение, зарплата, отношения с работодателем — ТК РК).",
        "en": "Your question concerns a labour dispute (dismissal, wages, relations with an employer — the Labour Code of the RK).",
    },
    "scope_area_offences": {
        "kk": "Сіздің сұрағыңыз әкімшілік құқық бұзушылықтарға жатады (айыппұлдар, хаттамалар, құқықтан айыру — ҚР ӘҚБтК).",
        "ru": "Ваш вопрос относится к административным правонарушениям (штрафы, протоколы, лишение прав — КоАП РК).",
        "en": "Your question concerns administrative offences (fines, police reports, licence suspension — the Code of Administrative Offences).",
    },
    "scope_area_land": {
        "kk": "Сіздің сұрағыңыз жер дауларына жатады (учаске шекаралары, қоршаулар, өз бетінше құрылыс, жерге құжаттар — ҚР Жер кодексі).",
        "ru": "Ваш вопрос относится к земельным спорам (границы участка, заборы, самострой, документы на землю — Земельный кодекс РК).",
        "en": "Your question concerns a land dispute (plot boundaries, fences, unauthorised construction, land documents — the Land Code of the RK).",
    },
    "scope_area_tax": {
        "kk": "Сіздің сұрағыңыз салық дауларына жатады (салықтар, шоттарды бұғаттау, ЖК мен ЖШС даулары — ҚР Салық кодексі).",
        "ru": "Ваш вопрос относится к налоговым спорам (налоги, блокировка счетов, споры ИП и ТОО — Налоговый кодекс РК).",
        "en": "Your question concerns a tax dispute (taxes, blocked accounts, disputes of sole traders and companies — the Tax Code of the RK).",
    },
    "scope_area_civil": {
        "kk": "Сіздің сұрағыңыз азаматтық және отбасылық дауларға жатады (қарыздар, тауарды қайтару, несиелер, ажырасу, алимент, мұра, есептеулер — ҚР АК және НОК).",
        "ru": "Ваш вопрос относится к гражданским и семейным спорам (долги, возврат товара, кредиты, развод, алименты, наследство, расчёты — ГК и КоБС РК).",
        "en": "Your question concerns a civil or family dispute (debts, returning goods, loans, divorce, alimony, inheritance, calculations — the Civil Code and the Marriage and Family Code of the RK).",
    },
    "scope_area_other": {
        "kk": "Сіздің сұрағыңыз мемлекеттік органның жауабына шағым жасауға жатпайды.",
        "ru": "Ваш вопрос не относится к обжалованию ответа госоргана.",
        "en": "Your question is not about appealing a reply from a state body.",
    },
    "victories_submit_disabled": {
        "kk": "«Жеңістер таспасына» жаңа оқиғаларды қабылдау уақытша жабық (пысықталуда). Жарияланған оқиғаларды оқуға болады.",
        "ru": "Приём новых историй в «Ленту побед» временно закрыт (на доработке). Опубликованные истории доступны для чтения.",
        "en": "New stories for the “Victory feed” are temporarily not accepted (under revision). Published stories stay open to read.",
    },
    "sos_disabled": {
        "kk": "«SOS: Құйрықтылар» модулі уақытша пысықталуда: жаңа сигналдар, фотоесептер мен жазылымдар қабылданбайды. "
              "Жазылымнан бас тарту әрқашан жұмыс істейді.",
        "ru": "Модуль «SOS: Хвостатые» временно на доработке: новые сигналы, фотоотчёты и подписки не принимаются. "
              "Отписка от рассылки работает всегда.",
        "en": "The “SOS: Paws” module is temporarily under revision: new alerts, photo reports and subscriptions are "
              "not accepted. Unsubscribing always works.",
    },
    "smas_disabled": {
        "kk": "Мамандандырылған ауданаралық әкімшілік сотқа (МАӘС) әкімшілік талап арыз жасау уақытша пысықталуда. "
              "eOtinish арқылы шағым немесе бастапқы өтініш дайындауға болады.",
        "ru": "Генерация административных исков в СМАС временно на доработке. Пока можно подготовить жалобу "
              "через eOtinish или первичное обращение.",
        "en": "Generating administrative claims to the SIAC is temporarily under revision. You can still "
              "prepare an eOtinish complaint or a first application.",
    },
    "law_need_text": {
        "kk": "Мемлекеттік орган жауабының мәтінін қосыңыз немесе жағдайды сипаттаңыз (кемінде екі сөйлем)",
        "ru": "Добавьте текст ответа госоргана или опишите ситуацию (минимум пару предложений)",
        "en": "Add the authority’s response or describe the situation (at least a couple of sentences)",
    },
    "law_doc_title": {"kk": "Талдау", "ru": "Разбор", "en": "Analysis"},
    "doc_not_found":{"kk": "Құжат табылмады", "ru": "Документ не найден", "en": "Document not found"},
    "verify_wrong":{"kk": "Код қате", "ru": "Неверный код", "en": "Wrong code"},
    "verify_tg_off": {
        "kk": "Telegram-бот уақытша қолжетімсіз",
        "ru": "Telegram-бот временно недоступен",
        "en": "The Telegram bot is temporarily unavailable",
    },
    "sos_report_required": {
        "kk": "Сигнал тек құтқару туралы фото-есеппен жабылады",
        "ru": "Сигнал закрывается только с фото-отчётом о спасении",
        "en": "An alert can only be closed with a rescue photo report",
    },
    "sos_report_photo_required": {
        "kk": "Құтқарылған жануардың кемінде 1 фотосын тіркеңіз",
        "ru": "Прикрепите хотя бы 1 фото спасённого животного",
        "en": "Please attach at least 1 photo of the rescued animal",
    },
    "sos_report_text": {
        "kk": "Не істелгенін қысқаша жазыңыз (кемінде 10 таңба)",
        "ru": "Коротко опишите, что сделано (минимум 10 символов)",
        "en": "Briefly describe what was done (at least 10 characters)",
    },
    "sos_report_closed": {
        "kk": "Бұл сигнал жабылып қойған",
        "ru": "Этот сигнал уже закрыт",
        "en": "This alert has already been closed",
    },
    "sos_report_limit": {
        "kk": "Тәулігіне {n} фото-есептен артық емес",
        "ru": "Не больше {n} фото-отчётов в сутки",
        "en": "No more than {n} photo reports per 24 hours",
    },
    "sos_not_yours": {
        "kk": "Сигналды тек оның авторы немесе әкімші жаба алады",
        "ru": "Закрыть сигнал может только его автор или администратор",
        "en": "Only the author or the administrator can close this alert",
    },
    "sos_email": {"kk": "E-mail мекенжайын тексеріңіз", "ru": "Проверьте адрес e-mail", "en": "Please check the e-mail address"},
    "sos_mail_off": {
        "kk": "E-mail таратылымы уақытша қолжетімсіз",
        "ru": "Email-рассылка временно недоступна",
        "en": "E-mail delivery is temporarily unavailable",
    },
    "sos_mail_limit": {
        "kk": "Хаттар тым көп: бір мекенжайға 10 минутта 3 хаттан артық емес. Кейінірек қайталаңыз.",
        "ru": "Слишком много писем: не больше 3 на один адрес за 10 минут. Попробуйте позже.",
        "en": "Too many e-mails: no more than 3 per address in 10 minutes. Please try again later.",
    },
    "sos_duplicate": {"kk": "Бұл мекенжай осы аймақта бұрыннан бар", "ru": "Этот адрес уже есть в этом регионе", "en": "This address is already listed for this region"},
    "sos_mail_failed": {
        "kk": "Resend хатты қабылдамады (мәртебе {status})",
        "ru": "Resend не принял письмо (статус {status})",
        "en": "Resend did not accept the e-mail (status {status})",
    },
}


def pick_lang(x_lang: str | None, accept_language: str | None) -> str:
    for raw in (x_lang or "", (accept_language or "").split(",")[0]):
        code = raw.strip().lower()[:2]
        if code in LANGS:
            return code
    return "ru"


def tr(key: str, **kw) -> str:
    entry = MESSAGES[key]
    text = entry.get(LANG.get()) or entry["ru"]
    return text.format(**kw) if kw else text
