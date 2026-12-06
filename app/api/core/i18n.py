from typing import Dict, Any
SUPPORTED_LOCALES = ("en", "ru", "cs")
messages: Dict[str, Dict[str, str]] = {
    "visit_price_currency_explicit_required": {
        "en": "The visit uses a different saved currency. Changing its services or staff requires an explicit new price and currency.",
        "ru": "У визита сохранена другая валюта. Для смены услуги или мастера нужно явно задать новую цену и валюту.",
        "cs": "Návštěva má uloženou jinou měnu. Změna služeb nebo pracovníka vyžaduje výslovné zadání nové ceny a měny.",
    },
    "loyalty_payment_history_review": {
        "en": "The price currency or past bonus payments need review. A reliable price after bonuses cannot be confirmed.",
        "ru": "Валюта цены или прошлые бонусные операции требуют проверки. Достоверную цену после бонусов подтвердить нельзя.",
        "cs": "Měna ceny nebo dřívější bonusové operace vyžadují kontrolu. Spolehlivou cenu po bonusech nelze potvrdit.",
    },
    "loyalty_payment_quote_required": {
        "en": "The exact bonus payment amount must be confirmed against the saved visit price.",
        "ru": "Точную сумму оплаты бонусами нужно подтвердить по сохранённой цене визита.",
        "cs": "Přesnou částku platby bonusy je nutné potvrdit podle uložené ceny návštěvy.",
    },
    "loyalty_payment_checkout_exists": {
        "en": "This visit already has an external checkout. Review that payment separately before applying bonuses.",
        "ru": "По визиту уже создана внешняя оплата. Перед списанием бонусов нужна отдельная проверка этого расчёта.",
        "cs": "Pro návštěvu již existuje externí platba. Před použitím bonusů je nutné samostatně zkontrolovat toto vyúčtování.",
    },
    "loyalty_payment_settlement_required": {
        "en": "This visit already has a payment, gift or bonus record. A separate settlement correction is required.",
        "ru": "По визиту уже есть оплата, сертификат или бонусная операция. Нужна отдельная корректировка расчёта.",
        "cs": "U návštěvy je již zaznamenána platba, poukaz nebo bonusová operace. Je nutná samostatná oprava vyúčtování.",
    },
    "visit_loyalty_review_required": {
        "en": "The visit was saved, but its bonus result could not be confirmed. Check the bonus history before retrying.",
        "ru": "Визит сохранён, но результат начисления бонусов не подтверждён. Проверьте историю бонусов перед повторной операцией.",
        "cs": "Návštěva byla uložena, ale výsledek připsání bonusů se nepodařilo potvrdit. Před opakováním zkontrolujte historii bonusů.",
    },
    "loyalty_cashback_visit_required": {"en": "Choose a visit before using points or cashback.", "ru": "Выберите визит перед списанием баллов или кешбэка.", "cs": "Vyberte návštěvu před použitím bodů nebo cashbacku."},
    "loyalty_cashback_currency_unavailable": {"en": "This cashback has no confirmed currency for this visit. A separate balance correction is required.", "ru": "Валюта кешбэка для этого визита не подтверждена. Нужна отдельная корректировка баланса.", "cs": "Měna cashbacku pro tuto návštěvu není potvrzena. Je nutná samostatná oprava zůstatku."},
    "loyalty_points_currency_unavailable": {"en": "Points cannot use the current conversion rate for a visit in another or unknown currency.", "ru": "Для визита в другой или неизвестной валюте нельзя применять текущий курс бонусных баллов.", "cs": "U návštěvy v jiné nebo neznámé měně nelze použít aktuální převodní kurz bodů."},
    "loyalty_cashback_amount_invalid": {"en": "Check the cashback amount. Use a finite amount with at most two decimal places.", "ru": "Проверьте сумму кешбэка: укажите допустимое число максимум с двумя знаками после запятой.", "cs": "Zkontrolujte částku cashbacku: použijte platné číslo nejvýše se dvěma desetinnými místy."},
    "loyalty_payment_already_recorded": {"en": "A loyalty payment is already recorded for this visit. Use a separate correction to change it.", "ru": "По визиту уже записано списание бонусов. Для изменения нужна отдельная корректировка.", "cs": "U návštěvy je již zaznamenána platba bonusy. Pro změnu je nutná samostatná oprava."},
    "loyalty_payment_amount_unavailable": {"en": "There is no available amount for a loyalty payment. Check the visit price and the program limit.", "ru": "Нет доступной суммы для оплаты бонусами. Проверьте цену визита и лимит программы.", "cs": "Pro platbu bonusy není dostupná částka. Zkontrolujte cenu návštěvy a limit programu."},

    "loyalty_balance_insufficient": {
        "en": "There are not enough points or cashback for this payment.",
        "ru": "Для этой оплаты недостаточно бонусных баллов или кешбэка.",
        "cs": "Na tuto platbu není dostatek bodů nebo cashbacku.",
    },
    "visit_price_quote_changed": {
        "en": "The stored price has changed. Refresh the quote and try again.",
        "ru": "Цена записи уже изменилась. Обновите данные и повторите попытку.",
        "cs": "Cena návštěvy se již změnila. Aktualizujte údaje a zkuste to znovu.",
    },
    "visit_price_items_invalid": {
        "en": "Provide a price for every procedure in this visit, without replacing procedure IDs.",
        "ru": "Укажите цену для каждой процедуры записи, сохранив её идентификатор.",
        "cs": "Zadejte cenu pro každý úkon návštěvy a zachovejte jeho identifikátor.",
    },
    "visit_price_invalid": {
        "en": "Check the currency and prices. Use nonnegative amounts with at most two decimal places.",
        "ru": "Проверьте валюту и цены. Суммы должны быть неотрицательными, максимум с двумя знаками после запятой.",
        "cs": "Zkontrolujte měnu a ceny. Částky musí být nezáporné, nejvýše se dvěma desetinnými místy.",
    },
    "visit_price_settlement_required": {
        "en": "This visit has recorded payments or bonuses. A separate settlement correction is required before changing its price.",
        "ru": "По визиту уже есть оплата или бонусные операции. Для изменения цены сначала нужна отдельная корректировка расчёта.",
        "cs": "U návštěvy jsou zaznamenány platby nebo bonusové operace. Před změnou ceny je nutná samostatná oprava vyúčtování.",
    },
    "visit_price_payment_pending": {
        "en": "Finish or cancel the pending payment before changing this visit's price.",
        "ru": "Перед изменением цены завершите или отмените незавершённую оплату визита.",
        "cs": "Před změnou ceny návštěvy dokončete nebo zrušte nevyřízenou platbu.",
    },
    "visit_price_correction_not_needed": {
        "en": "Nothing has been paid or redeemed for this visit yet. Change its price directly instead.",
        "ru": "По визиту ещё нет оплат и списаний. Измените цену обычным способом.",
        "cs": "U návštěvy zatím nejsou žádné platby ani čerpání. Změňte cenu přímo.",
    },
    "visit_price_correction_unchanged": {
        "en": "The new price and currency are the same as the current ones.",
        "ru": "Новая цена и валюта совпадают с текущими.",
        "cs": "Nová cena a měna jsou stejné jako současné.",
    },
    "visit_price_correction_key_conflict": {
        "en": "This correction was already saved with different details. Reload the visit and try again.",
        "ru": "Эта корректировка уже сохранена с другими данными. Обновите визит и попробуйте снова.",
        "cs": "Tato oprava už byla uložena s jinými údaji. Načtěte návštěvu znovu a zkuste to znovu.",
    },
    "visit_price_correction_unavailable": {
        "en": "Price corrections are available only for visits of a business.",
        "ru": "Корректировка цены доступна только для визитов салона.",
        "cs": "Opravu ceny lze provést jen u návštěv podniku.",
    },
    "visit_settlement_amount_invalid": {
        "en": "Enter an amount above zero with at most two decimal places.",
        "ru": "Укажите сумму больше нуля, максимум с двумя знаками после запятой.",
        "cs": "Zadejte částku vyšší než nula, nejvýše se dvěma desetinnými místy.",
    },
    "visit_settlement_reason_invalid": {
        "en": "Explain the entry in a few words.",
        "ru": "Коротко поясните, что это за запись.",
        "cs": "Krátce vysvětlete, o jaký záznam jde.",
    },
    "visit_settlement_entry_key_conflict": {
        "en": "This entry was already saved with different details. Reload the visit and try again.",
        "ru": "Эта запись уже сохранена с другими данными. Обновите визит и попробуйте снова.",
        "cs": "Tento záznam už byl uložen s jinými údaji. Načtěte návštěvu znovu a zkuste to znovu.",
    },
    "visit_settlement_currency_mismatch": {
        "en": "The amount must be in the currency of the visit price. Change the visit price first if the currency is wrong.",
        "ru": "Сумма должна быть в валюте цены визита. Если валюта неверная, сначала исправьте цену визита.",
        "cs": "Částka musí být v měně ceny návštěvy. Pokud je měna špatně, nejdřív opravte cenu návštěvy.",
    },
    "visit_settlement_balance_review": {
        "en": "The balance can't be confirmed yet: some amounts are unknown, a payment is still in progress, or money is recorded in another currency.",
        "ru": "Остаток пока нельзя подтвердить: часть сумм неизвестна, оплата ещё идёт или деньги записаны в другой валюте.",
        "cs": "Zůstatek zatím nelze potvrdit: některé částky nejsou známé, platba ještě probíhá nebo jsou peníze zapsány v jiné měně.",
    },
    "visit_settlement_currency_unknown": {
        "en": "This visit has no currency yet. Confirm the visit currency before recording money.",
        "ru": "У визита ещё нет валюты. Подтвердите валюту визита, прежде чем записывать суммы.",
        "cs": "Návštěva zatím nemá měnu. Před zapsáním částky potvrďte měnu návštěvy.",
    },
    "visit_settlement_unavailable": {
        "en": "Payments and charges can be recorded only for visits of a business.",
        "ru": "Оплаты и начисления можно записывать только для визитов салона.",
        "cs": "Platby a poplatky lze zapisovat jen u návštěv podniku.",
    },
    "legacy_currency_count_changed": {
        "en": "The number of visits without a currency changed. Check the preview again.",
        "ru": "Количество визитов без валюты изменилось. Проверьте предпросмотр ещё раз.",
        "cs": "Počet návštěv bez měny se změnil. Zkontrolujte náhled znovu.",
    },
    "legacy_currency_nothing_to_confirm": {
        "en": "All visits already have a currency.",
        "ru": "У всех визитов уже указана валюта.",
        "cs": "Všechny návštěvy už mají měnu.",
    },
    "visit_price_retry": {
        "en": "The visit is being updated. Please try again.",
        "ru": "Запись сейчас изменяется. Повторите попытку.",
        "cs": "Návštěva se právě upravuje. Zkuste to prosím znovu.",
    },
    "visitor_actions_unavailable": {
        "en": "Actions for this booking are temporarily unavailable. Contact the business.",
        "ru": "Действия с этой записью временно недоступны. Свяжитесь с салоном.",
        "cs": "Akce u této rezervace nejsou nyní dostupné. Kontaktujte salon.",
    },
    "visitor_action_retry": {
        "en": "This booking is being updated. Try again shortly.",
        "ru": "Запись сейчас обновляется. Повторите попытку немного позже.",
        "cs": "Rezervace se právě aktualizuje. Zkuste to za chvíli znovu.",
    },
    "visitor_email_change_requested": {
        "en": "Your request to confirm the new email address has been accepted.",
        "ru": "Запрос подтверждения новой почты принят.",
        "cs": "Žádost o potvrzení nové e-mailové adresy byla přijata.",
    },
    "visitor_email_change_mail_unavailable": {
        "en": "Email change confirmation mail is unavailable. Try again later.",
        "ru": "Письмо для подтверждения смены почты пока недоступно. Повторите попытку позже.",
        "cs": "E-mail pro potvrzení změny adresy není dostupný. Zkuste to později.",
    },
    "visitor_email_change_recipient_invalid": {
        "en": "Enter a valid new email address.",
        "ru": "Укажите корректный новый адрес почты.",
        "cs": "Zadejte platnou novou e-mailovou adresu.",
    },
    "visitor_email_change_invalid": {
        "en": "This email confirmation is invalid, expired or unavailable for your account.",
        "ru": "Подтверждение почты недействительно, истекло или недоступно для вашего аккаунта.",
        "cs": "Potvrzení e-mailu je neplatné, vypršelo nebo není pro váš účet dostupné.",
    },
    "visitor_email_change_conflict": {
        "en": "The email change could not be completed. Try again or use a different address.",
        "ru": "Не удалось изменить почту. Повторите попытку или используйте другой адрес.",
        "cs": "E-mail se nepodařilo změnit. Zkuste to znovu nebo použijte jinou adresu.",
    },
    "visitor_history_cursor_invalid": {
        "en": "Refresh the history and try again.",
        "ru": "Обновите историю и повторите попытку.",
        "cs": "Obnovte historii a zkuste to znovu.",
    },
    "visitor_history_visit_unavailable": {
        "en": "The visit is not available.",
        "ru": "Визит недоступен.",
        "cs": "Návštěva není dostupná.",
    },
    "server_busy": {
        "en": "The server is busy right now. Try again in a few seconds.",
        "ru": "Сервер сейчас занят. Повторите через несколько секунд.",
        "cs": "Server je teď přetížen. Zkuste to za pár sekund znovu.",
    },
    "concurrent_update": {
        "en": "The record changed. Refresh the page and try again.",
        "ru": "Запись изменилась. Обновите страницу и повторите попытку.",
        "cs": "Záznam se změnil. Obnovte stránku a zkuste to znovu.",
    },
    # analytics insights - str.format templates
    "insight_low_retention_title": {"en": "Low Retention Rate", "ru": "Низкое удержание клиентов", "cs": "Nízké udržení klientů"},
    "insight_low_retention": {
        "en": "30-day retention is {value}%, which is below optimal levels.",
        "ru": "Удержание за 30 дней — {value}%, это ниже желаемого уровня.",
        "cs": "Udržení za 30 dní je {value} %, což je pod optimální úrovní.",
    },
    "insight_top_service_title": {"en": "Top Service by Client Return", "ru": "Услуга, ради которой возвращаются", "cs": "Služba, kvůli které se klienti vracejí"},
    "insight_top_service": {
        "en": "Service '{name}' has the highest client return rate ({value} visits per client).",
        "ru": "У услуги «{name}» самый высокий возврат клиентов: {value} визита на клиента.",
        "cs": "Služba „{name}“ má nejvyšší návratnost klientů ({value} návštěvy na klienta).",
    },
    "insight_revenue_decline_title": {"en": "Revenue Decline", "ru": "Выручка снизилась", "cs": "Pokles tržeb"},
    "insight_revenue_decline": {
        "en": "Revenue decreased by {value}% compared to last month.",
        "ru": "Выручка снизилась на {value}% по сравнению с прошлым месяцем.",
        "cs": "Tržby klesly o {value} % oproti minulému měsíci.",
    },
    "insight_revenue_growth_title": {"en": "Revenue Growth", "ru": "Рост выручки", "cs": "Růst tržeb"},
    "insight_revenue_growth": {
        "en": "Revenue increased by {value}% compared to last month!",
        "ru": "Выручка выросла на {value}% по сравнению с прошлым месяцем!",
        "cs": "Tržby vzrostly o {value} % oproti minulému měsíci!",
    },
    "insight_load_title": {"en": "Load Distribution", "ru": "Загрузка по дням", "cs": "Vytížení podle dnů"},
    "insight_load": {
        "en": "{busy} are busiest ({busy_count} visits), while {quiet} are quietest ({quiet_count} visits).",
        "ru": "Больше всего визитов по {busy} ({busy_count}), меньше всего — по {quiet} ({quiet_count}).",
        "cs": "Nejvíc návštěv bývá {busy} ({busy_count}), nejméně {quiet} ({quiet_count}).",
    },
    # weekday as it reads inside insight_load: "Mondays", "по понедельникам", "v pondělí"; 0 = Sunday like Postgres dow
    "weekday_0": {"en": "Sundays", "ru": "воскресеньям", "cs": "v neděli"},
    "weekday_1": {"en": "Mondays", "ru": "понедельникам", "cs": "v pondělí"},
    "weekday_2": {"en": "Tuesdays", "ru": "вторникам", "cs": "v úterý"},
    "weekday_3": {"en": "Wednesdays", "ru": "средам", "cs": "ve středu"},
    "weekday_4": {"en": "Thursdays", "ru": "четвергам", "cs": "ve čtvrtek"},
    "weekday_5": {"en": "Fridays", "ru": "пятницам", "cs": "v pátek"},
    "weekday_6": {"en": "Saturdays", "ru": "субботам", "cs": "v sobotu"},
    "benchmarks_not_enough": {
        "en": "Not enough businesses (need at least {need}, have {have})",
        "ru": "Пока мало салонов для сравнения: нужно хотя бы {need}, сейчас {have}.",
        "cs": "Zatím málo podniků pro srovnání: potřeba alespoň {need}, nyní {have}.",
    },
    "request_conflict": {
        "en": "This request key was already used for different data or another workspace",
        "ru": "Этот ключ запроса уже использован для других данных или другого бизнеса",
        "cs": "Tento klíč požadavku byl již použit pro jiná data nebo jiné pracoviště",
    },
    "assistant_new_conversation": {
        "en": "New chat",
        "ru": "Новый чат",
        "cs": "Nový chat",
    },
    "conversation_not_found": {
        "en": "Conversation not found",
        "ru": "Разговор не найден",
        "cs": "Konverzace nenalezena",
    },
    "2fa_disabled": {
        "en": "Two-factor authentication disabled",
        "ru": "Двухфакторная аутентификация отключена",
        "cs": "Dvoufázové ověření vypnuto",
    },
    "2fa_enabled": {
        "en": "Two-factor authentication enabled",
        "ru": "Двухфакторная аутентификация включена",
        "cs": "Dvoufázové ověření zapnuto",
    },
    "2fa_not_enabled": {
        "en": "Two-factor authentication is not enabled",
        "ru": "Двухфакторная аутентификация не включена",
        "cs": "Dvoufázové ověření není zapnuto",
    },
    "2fa_not_setup": {
        "en": "Set up two-factor authentication first",
        "ru": "Сначала настройте двухфакторную аутентификацию",
        "cs": "Nejprve nastavte dvoufázové ověření",
    },
    "adjustment_deleted": {
        "en": "Adjustment deleted",
        "ru": "Корректировка удалена",
        "cs": "Úprava smazána",
    },
    "adjustment_not_found": {
        "en": "Adjustment not found",
        "ru": "Корректировка не найдена",
        "cs": "Úprava nenalezena",
    },
    "business_id_required_for_client_creation": {
        "en": "Create a business first",
        "ru": "Сначала создайте бизнес",
        "cs": "Nejprve vytvořte firmu",
    },
    "client_exists": {
        "en": "This client is already in your list",
        "ru": "Этот клиент уже есть в вашем списке",
        "cs": "Tento klient už ve vašem seznamu je",
    },
    "ai_limit_reached": {
        "en": "The assistant's monthly limit is used up",
        "ru": "Месячный лимит помощника исчерпан",
        "cs": "Měsíční limit asistenta je vyčerpán",
    },
    "ai_saved_limit_reached": {
        "en": "The assistant's limit is used up. Try again after it resets.",
        "ru": "Лимит помощника исчерпан. Попробуйте после его обновления.",
        "cs": "Limit asistenta je vyčerpán. Zkuste to znovu po jeho obnovení.",
    },
    "ai_daily_limit_reached": {
        "en": "The assistant's daily limit is used up",
        "ru": "Дневной лимит помощника исчерпан",
        "cs": "Denní limit asistenta je vyčerpán",
    },
    "ai_busy": {
        "en": "The assistant is busy right now, try again in a moment",
        "ru": "Помощник сейчас занят, попробуйте чуть позже",
        "cs": "Asistent je teď zaneprázdněný, zkuste to za chvíli",
    },
    "ai_not_configured": {
        "en": "The assistant isn't set up yet",
        "ru": "Помощник ещё не настроен",
        "cs": "Asistent zatím není nastavený",
    },
    "ai_unavailable": {
        "en": "The assistant couldn't answer, try again",
        "ru": "Помощник не смог ответить, попробуйте ещё раз",
        "cs": "Asistent nedokázal odpovědět, zkuste to znovu",
    },
    "ai_plan_not_found": {
        "en": "This plan has expired or was already done - ask again",
        "ru": "Этот план устарел или уже выполнен — попросите заново",
        "cs": "Tento plán vypršel nebo už byl proveden - zeptejte se znovu",
    },
    "business_not_found": {
        "en": "Business not found",
        "ru": "Бизнес не найден",
        "cs": "Firma nenalezena",
    },
    "business_owner_id_required": {
        "en": "Business owner is required",
        "ru": "Нужно указать владельца бизнеса",
        "cs": "Je potřeba uvést majitele firmy",
    },
    "business_required": {
        "en": "This needs a business - create or join one first",
        "ru": "Нужен бизнес — сначала создайте его или присоединитесь",
        "cs": "Je potřeba firma - nejprve ji vytvořte nebo se připojte",
    },
    "questionnaire_not_found": {
        "en": "Questionnaire not found",
        "ru": "Анкета не найдена",
        "cs": "Dotazník nenalezen",
    },
    "questionnaire_empty": {
        "en": "Add at least one field before publishing",
        "ru": "Добавьте хотя бы одно поле перед публикацией",
        "cs": "Před publikováním přidejte alespoň jedno pole",
    },
    "questionnaire_invalid": {
        "en": "The questionnaire draft is invalid; fix its fields and try again",
        "ru": "Черновик анкеты некорректен; исправьте поля и попробуйте снова",
        "cs": "Koncept dotazníku je neplatný; opravte pole a zkuste to znovu",
    },
    "questionnaire_service_taken": {
        "en": "Another questionnaire is already bound to this service",
        "ru": "К этой услуге уже привязана другая анкета",
        "cs": "K této službě je již připojen jiný dotazník",
    },
    "questionnaire_not_available": {
        "en": "This visit's service has no published questionnaire",
        "ru": "У услуги этой записи нет опубликованной анкеты",
        "cs": "Služba této návštěvy nemá publikovaný dotazník",
    },
    "questionnaire_link_unavailable": {
        "en": "This questionnaire link is unavailable",
        "ru": "Эта ссылка на анкету недоступна",
        "cs": "Tento odkaz na dotazník není dostupný",
    },
    "questionnaire_answers_invalid": {
        "en": "Some answers are invalid; check the marked fields",
        "ru": "Некоторые ответы некорректны; проверьте отмеченные поля",
        "cs": "Některé odpovědi jsou neplatné; zkontrolujte označená pole",
    },
    "questionnaire_already_submitted": {
        "en": "This questionnaire was already submitted with different answers",
        "ru": "Эта анкета уже отправлена с другими ответами",
        "cs": "Tento dotazník již byl odeslán s jinými odpověďmi",
    },
    "questionnaire_response_not_found": {
        "en": "No questionnaire answers for this visit",
        "ru": "Для этой записи нет ответов на анкету",
        "cs": "Pro tuto návštěvu nejsou odpovědi z dotazníku",
    },
    "questionnaire_uploads_unavailable": {
        "en": "File uploads are not configured",
        "ru": "Загрузка файлов не настроена",
        "cs": "Nahrávání souborů není nastaveno",
    },
    "questionnaire_attachment_type": {
        "en": "Files must be JPEG, PNG, WebP or PDF",
        "ru": "Файлы должны быть JPEG, PNG, WebP или PDF",
        "cs": "Soubory musí být JPEG, PNG, WebP nebo PDF",
    },
    "questionnaire_attachment_limit": {
        "en": "Too many files for this questionnaire",
        "ru": "Слишком много файлов для этой анкеты",
        "cs": "Příliš mnoho souborů pro tento dotazník",
    },
    "questionnaire_attachment_not_found": {
        "en": "Attachment not found",
        "ru": "Вложение не найдено",
        "cs": "Příloha nenalezena",
    },
    "questionnaire_attachment_missing": {
        "en": "The file was not uploaded",
        "ru": "Файл не был загружен",
        "cs": "Soubor nebyl nahrán",
    },
    "questionnaire_attachment_invalid": {
        "en": "The uploaded file does not match the declared type or size",
        "ru": "Загруженный файл не совпадает с заявленным типом или размером",
        "cs": "Nahraný soubor neodpovídá deklarovanému typu nebo velikosti",
    },
    "public_slug_taken": {
        "en": "This booking link is already taken, choose another one",
        "ru": "Эта ссылка для записи уже занята, выберите другую",
        "cs": "Tento odkaz pro rezervaci je již obsazený, vyberte jiný",
    },
    "public_booking_unavailable": {
        "en": "Online booking is not available at this link",
        "ru": "Онлайн-запись по этой ссылке недоступна",
        "cs": "Online rezervace na tomto odkazu není dostupná",
    },
    "notification_channel_unavailable": {
        "en": "This notification channel is not available",
        "ru": "Этот канал уведомлений недоступен",
        "cs": "Tento kanál oznámení není dostupný",
    },
    "notification_provider_not_ready": {
        "en": "The email provider is not configured yet, so notifications cannot be enabled",
        "ru": "Провайдер email ещё не подключён, поэтому уведомления нельзя включить",
        "cs": "Poskytovatel e-mailu zatím není nastaven, proto nelze oznámení zapnout",
    },
    "notification_delivery_not_found": {
        "en": "Delivery not found",
        "ru": "Доставка не найдена",
        "cs": "Doručení nebylo nalezeno",
    },
    "notification_not_retryable": {
        "en": "This delivery cannot be retried",
        "ru": "Эту доставку нельзя повторить",
        "cs": "Toto doručení nelze zopakovat",
    },
    "notification_delivery_disabled": {
        "en": "Notifications are disabled for this business",
        "ru": "Уведомления для этого бизнеса выключены",
        "cs": "Oznámení pro tento podnik jsou vypnutá",
    },
    "notification_test_recipient_missing": {
        "en": "Add an email address to your profile or business first",
        "ru": "Сначала добавьте email в профиль или в данные бизнеса",
        "cs": "Nejprve přidejte e-mail do profilu nebo do údajů podniku",
    },
    "portal_link_requested": {
        "en": "If this email belongs to a client of this salon, a sign-in link has been sent",
        "ru": "Если этот email принадлежит клиенту салона, ссылка для входа отправлена",
        "cs": "Pokud tento e-mail patří klientovi salonu, odkaz pro přihlášení byl odeslán",
    },
    "portal_link_invalid": {
        "en": "This sign-in link is invalid, has expired, or has already been used",
        "ru": "Ссылка для входа недействительна, истекла или уже использована",
        "cs": "Tento odkaz pro přihlášení je neplatný, vypršel nebo byl již použit",
    },
    "visitor_session_invalid": {
        "en": "Your visitor session has expired or is invalid. Sign in again.",
        "ru": "Сессия посетителя истекла или недействительна. Войдите снова.",
        "cs": "Relace návštěvníka vypršela nebo není platná. Přihlaste se znovu.",
    },
    "visitor_client_invite_invalid": {
        "en": "This client invitation is invalid or unavailable for your account.",
        "ru": "Приглашение недействительно или недоступно для вашего аккаунта.",
        "cs": "Tato pozvánka je neplatná nebo pro váš účet nedostupná.",
    },
    "visitor_client_invite_unavailable": {
        "en": "The salon can no longer confirm this invitation. Contact the salon.",
        "ru": "Салон больше не может подтвердить приглашение. Обратитесь в салон.",
        "cs": "Salon již nemůže potvrdit pozvánku. Kontaktujte salon.",
    },
    "visitor_client_invite_conflict": {
        "en": "This history cannot be attached to your account. Contact the salon.",
        "ru": "Не удалось присоединить историю к аккаунту. Обратитесь в салон.",
        "cs": "Historii nelze připojit k účtu. Kontaktujte salon.",
    },
    "visitor_client_invite_retry": {
        "en": "The salon permissions changed. Try accepting the invitation again.",
        "ru": "Права в салоне изменились. Повторите принятие приглашения.",
        "cs": "Oprávnění salonu se změnila. Zkuste pozvánku přijmout znovu.",
    },
    "visitor_invite_recipient_invalid": {
        "en": "Enter a valid email address for the invitation.",
        "ru": "Укажите корректную почту получателя приглашения.",
        "cs": "Zadejte platný e-mail příjemce pozvánky.",
    },
    "visitor_invite_retry": {
        "en": "The invitation could not be prepared. Try again.",
        "ru": "Не удалось подготовить приглашение. Повторите попытку.",
        "cs": "Pozvánku se nepodařilo připravit. Zkuste to znovu.",
    },
    "visitor_manage_claim_invalid": {
        "en": "This guest booking link cannot be attached to your account.",
        "ru": "Не удалось присоединить запись по этой гостевой ссылке.",
        "cs": "Rezervaci z tohoto odkazu nelze připojit k vašemu účtu.",
    },
    "visitor_manage_claim_conflict": {
        "en": "This booking cannot be attached to your account. Contact the salon.",
        "ru": "Не удалось присоединить запись к аккаунту. Обратитесь в салон.",
        "cs": "Rezervaci nelze připojit k účtu. Kontaktujte salon.",
    },
    "visitor_password_reset_requested": {
        "en": "Your password reset request has been accepted.",
        "ru": "Запрос восстановления пароля принят.",
        "cs": "Žádost o obnovení hesla byla přijata.",
    },
    "visitor_password_reset_unavailable": {
        "en": "Password recovery is temporarily unavailable. Try again later.",
        "ru": "Восстановление пароля временно недоступно. Попробуйте позже.",
        "cs": "Obnovení hesla je dočasně nedostupné. Zkuste to později.",
    },
    "visitor_password_reset_invalid": {
        "en": "The password reset link is invalid, expired or has already been used.",
        "ru": "Ссылка восстановления пароля недействительна, истекла или уже использована.",
        "cs": "Odkaz pro obnovu hesla je neplatný, vypršel nebo již byl použit.",
    },
    "visitor_registration_invalid": {
        "en": "The registration link is invalid, expired or has already been used.",
        "ru": "Ссылка регистрации недействительна, истекла или уже использована.",
        "cs": "Registrační odkaz je neplatný, vypršel nebo již byl použit.",
    },
    "visitor_registration_requested": {
        "en": "Your registration request has been accepted.",
        "ru": "Запрос регистрации принят.",
        "cs": "Žádost o registraci byla přijata.",
    },
    "visitor_registration_mail_unavailable": {
        "en": "Email registration is temporarily unavailable. Try again later.",
        "ru": "Регистрация по почте временно недоступна. Попробуйте позже.",
        "cs": "Registrace e-mailem je dočasně nedostupná. Zkuste to později.",
    },
    "visitor_registration_password_invalid": {
        "en": "The password does not meet the requirements. Choose another password.",
        "ru": "Пароль не соответствует требованиям. Выберите другой пароль.",
        "cs": "Heslo nesplňuje požadavky. Zvolte jiné heslo.",
    },
    "visitor_registration_unavailable": {
        "en": "Registration could not be completed. Sign in or recover your account.",
        "ru": "Не удалось завершить регистрацию. Войдите или восстановите доступ.",
        "cs": "Registraci nelze dokončit. Přihlaste se nebo obnovte přístup.",
    },
    "visitor_google_unavailable": {
        "en": "Google sign-in is temporarily unavailable. Try again later.",
        "ru": "Вход через Google временно недоступен. Попробуйте позже.",
        "cs": "Přihlášení přes Google je dočasně nedostupné. Zkuste to později.",
    },
    "visitor_google_origin_invalid": {
        "en": "This website is not allowed to use Google sign-in.",
        "ru": "Этот адрес сайта не разрешён для входа через Google.",
        "cs": "Tato webová adresa nemá povolené přihlášení přes Google.",
    },
    "visitor_google_invalid": {
        "en": "Google sign-in could not be verified. Try signing in again.",
        "ru": "Не удалось подтвердить вход через Google. Повторите вход.",
        "cs": "Přihlášení přes Google nelze ověřit. Přihlaste se znovu.",
    },
    "visitor_google_link_required": {
        "en": "Sign in to your existing account before linking Google.",
        "ru": "Сначала войдите в существующий аккаунт, затем привяжите Google.",
        "cs": "Nejprve se přihlaste ke stávajícímu účtu a pak propojte Google.",
    },
    "visitor_google_retry": {
        "en": "The account changed during sign-in. Try signing in again.",
        "ru": "Аккаунт изменился во время входа. Повторите вход.",
        "cs": "Účet se během přihlašování změnil. Přihlaste se znovu.",
    },
    "visitor_recent_auth_required": {
        "en": "Sign in again before changing your account security settings.",
        "ru": "Повторите вход перед изменением настроек безопасности аккаунта.",
        "cs": "Před změnou zabezpečení účtu se přihlaste znovu.",
    },
    "visitor_google_identity_in_use": {
        "en": "This Google account is already linked to another visitor account.",
        "ru": "Этот Google-аккаунт уже привязан к другому аккаунту посетителя.",
        "cs": "Tento účet Google je již propojen s jiným účtem návštěvníka.",
    },
    "portal_session_invalid": {
        "en": "The client session is invalid or has expired",
        "ru": "Клиентская сессия недействительна или истекла",
        "cs": "Klientská relace je neplatná nebo vypršela",
    },
    "portal_visit_not_found": {
        "en": "Visit not found",
        "ru": "Визит не найден",
        "cs": "Návštěva nenalezena",
    },
    "waitlist_joined": {
        "en": "You are on the waitlist. This is not a booking yet.",
        "ru": "Вы в листе ожидания. Это пока не запись.",
        "cs": "Jste v pořadníku. Zatím to není rezervace.",
    },
    "waitlist_offer_unavailable": {
        "en": "This waitlist link is invalid or no longer available",
        "ru": "Ссылка листа ожидания недействительна или больше недоступна",
        "cs": "Tento odkaz pořadníku je neplatný nebo už není dostupný",
    },
    "waitlist_offer_expired": {
        "en": "This offer has expired; the time may already be taken",
        "ru": "Срок предложения истёк; время могло быть занято",
        "cs": "Platnost nabídky vypršela; čas už může být obsazen",
    },
    "waitlist_offer_conflict": {
        "en": "This time was just taken. Your waitlist request stays active.",
        "ru": "Это время только что заняли. Заявка в листе ожидания остаётся активной.",
        "cs": "Tento čas byl právě obsazen. Vaše žádost v pořadníku zůstává aktivní.",
    },
    "waitlist_offer_declined": {
        "en": "Offer declined",
        "ru": "Предложение отклонено",
        "cs": "Nabídka odmítnuta",
    },
    "waitlist_left": {
        "en": "You left the waitlist",
        "ru": "Вы вышли из листа ожидания",
        "cs": "Odešli jste z pořadníku",
    },
    "waitlist_entry_closed": {
        "en": "This waitlist request is already closed",
        "ru": "Эта заявка в листе ожидания уже закрыта",
        "cs": "Tato žádost v pořadníku je již uzavřena",
    },
    "waitlist_entry_not_found": {
        "en": "Waitlist request not found",
        "ru": "Заявка в листе ожидания не найдена",
        "cs": "Žádost v pořadníku nebyla nalezena",
    },
    "password_reset_requested": {
        "en": "If an account with this email exists, a reset link has been sent",
        "ru": "Если аккаунт с таким email существует, ссылка для сброса отправлена",
        "cs": "Pokud účet s tímto e-mailem existuje, odkaz pro obnovení byl odeslán",
    },
    "password_reset_invalid_token": {
        "en": "This reset link is invalid or has expired",
        "ru": "Эта ссылка для сброса недействительна или истекла",
        "cs": "Tento odkaz pro obnovení je neplatný nebo vypršel",
    },
    "password_reset_success": {
        "en": "Password changed. Sign in with your new password",
        "ru": "Пароль изменён. Войдите с новым паролем",
        "cs": "Heslo bylo změněno. Přihlaste se novým heslem",
    },
    "password_setup_sent": {
        "en": "We sent a link to set your password to your email",
        "ru": "Мы отправили на вашу почту ссылку для установки пароля",
        "cs": "Na váš e-mail jsme poslali odkaz pro nastavení hesla",
    },
    "password_already_set": {
        "en": "This account already has a password. Change it instead",
        "ru": "У аккаунта уже есть пароль. Его можно сменить",
        "cs": "Tento účet už má heslo. Můžete ho změnit",
    },
    "password_not_set": {
        "en": "This account has no password yet. Set one through the email link first",
        "ru": "У аккаунта ещё нет пароля. Сначала установите его по ссылке из письма",
        "cs": "Tento účet zatím nemá heslo. Nejdřív ho nastavte přes odkaz v e-mailu",
    },
    "password_email_missing": {
        "en": "Add an email to your account to set a password",
        "ru": "Чтобы установить пароль, добавьте email в аккаунт",
        "cs": "Pro nastavení hesla přidejte k účtu e-mail",
    },
    "current_password_invalid": {
        "en": "The current password is wrong",
        "ru": "Текущий пароль указан неверно",
        "cs": "Současné heslo není správné",
    },
    "public_service_unavailable": {
        "en": "This service is not available for online booking",
        "ru": "Эта услуга недоступна для онлайн-записи",
        "cs": "Tato služba není dostupná pro online rezervaci",
    },
    "public_staff_unavailable": {
        "en": "This specialist is not available for the selected service",
        "ru": "Этот мастер недоступен для выбранной услуги",
        "cs": "Tento specialista není pro vybranou službu dostupný",
    },
    "public_invalid_date_range": {
        "en": "Choose a date range of at most 14 days",
        "ru": "Выберите диапазон не больше 14 дней",
        "cs": "Vyberte rozsah nejvýše 14 dní",
    },
    "public_slot_unavailable": {
        "en": "This time is no longer available, pick another one",
        "ru": "Это время уже занято, выберите другое",
        "cs": "Tento čas už není volný, vyberte jiný",
    },
    "public_booking_request_conflict": {
        "en": "This request key was already used with different booking details",
        "ru": "Этот ключ запроса уже использован с другими данными записи",
        "cs": "Tento klíč požadavku už byl použit s jinými údaji rezervace",
    },
    "public_booking_in_progress": {
        "en": "This booking is already being processed, try again in a moment",
        "ru": "Эта запись уже обрабатывается, попробуйте через момент",
        "cs": "Tato rezervace se již zpracovává, zkuste to za chvíli",
    },
    "public_payment_unavailable": {
        "en": "The deposit checkout is temporarily unavailable; the booking was not confirmed",
        "ru": "Оплата предоплаты временно недоступна; запись не подтверждена",
        "cs": "Platba zálohy je dočasně nedostupná; rezervace nebyla potvrzena",
    },
    "deposit_invalid": {
        "en": "Choose a positive deposit: a fixed amount or 1-100 percent",
        "ru": "Укажите положительную предоплату: фиксированную сумму или 1-100 процентов",
        "cs": "Zadejte kladnou zálohu: pevnou částku nebo 1-100 procent",
    },
    "payment_not_found": {
        "en": "This payment is unavailable",
        "ru": "Эта оплата недоступна",
        "cs": "Tato platba není dostupná",
    },
    "refund_not_found": {
        "en": "This payment is unavailable",
        "ru": "Эта оплата недоступна",
        "cs": "Tato platba není dostupná",
    },
    "refund_unavailable": {
        "en": "Only a paid deposit can be refunded",
        "ru": "Вернуть можно только оплаченную предоплату",
        "cs": "Vrátit lze pouze zaplacenou zálohu",
    },
    "refund_amount_invalid": {
        "en": "The refund amount must be within the unrefunded balance",
        "ru": "Сумма возврата должна быть в пределах невозвращённого остатка",
        "cs": "Částka vrácení musí být v rámci nevráceného zůstatku",
    },
    "refund_key_conflict": {
        "en": "This refund key was already used with another amount",
        "ru": "Этот ключ возврата уже использован с другой суммой",
        "cs": "Tento klíč vrácení už byl použit s jinou částkou",
    },
    "refund_provider_unavailable": {
        "en": "Refunds are temporarily unavailable",
        "ru": "Возвраты временно недоступны",
        "cs": "Vrácení je dočasně nedostupné",
    },
    "booking_manage_link_unavailable": {
        "en": "This booking link is unavailable",
        "ru": "Эта ссылка на запись недоступна",
        "cs": "Tento odkaz na rezervaci není dostupný",
    },
    "booking_cancel_too_late": {
        "en": "This booking can no longer be cancelled online; contact the business",
        "ru": "Эту запись уже нельзя отменить онлайн; свяжитесь с салоном",
        "cs": "Tuto rezervaci už nelze zrušit online; kontaktujte firmu",
    },
    "booking_cancel_completed": {
        "en": "A completed visit can't be cancelled",
        "ru": "Завершённый визит нельзя отменить",
        "cs": "Dokončenou návštěvu nelze zrušit",
    },
    "booking_cancel_in_progress": {
        "en": "A visit that has already started can't be cancelled online",
        "ru": "Начавшийся визит нельзя отменить онлайн",
        "cs": "Zahájenou návštěvu nelze zrušit online",
    },
    "booking_cancel_already": {
        "en": "This booking is already cancelled",
        "ru": "Эта запись уже отменена",
        "cs": "Tato rezervace je již zrušena",
    },
    "booking_cancel_unavailable": {
        "en": "This booking can't be cancelled",
        "ru": "Эту запись нельзя отменить",
        "cs": "Tuto rezervaci nelze zrušit",
    },
    "booking_confirm_completed": {
        "en": "A completed visit can't be confirmed",
        "ru": "Завершённый визит нельзя подтвердить",
        "cs": "Dokončenou návštěvu nelze potvrdit",
    },
    "booking_confirm_in_progress": {
        "en": "A visit that has already started can't be confirmed",
        "ru": "Начавшийся визит нельзя подтвердить",
        "cs": "Zahájenou návštěvu nelze potvrdit",
    },
    "booking_confirm_cancelled": {
        "en": "This booking is already cancelled",
        "ru": "Эта запись уже отменена",
        "cs": "Tato rezervace je již zrušena",
    },
    "booking_confirm_unavailable": {
        "en": "This booking can't be confirmed",
        "ru": "Эту запись нельзя подтвердить",
        "cs": "Tuto rezervaci nelze potvrdit",
    },
    "booking_confirm_started": {
        "en": "This visit has already started",
        "ru": "Этот визит уже начался",
        "cs": "Tato návštěva již začala",
    },
    "booking_reschedule_too_late": {
        "en": "This booking can no longer be rescheduled online; contact the business",
        "ru": "Эту запись уже нельзя перенести онлайн; свяжитесь с салоном",
        "cs": "Tuto rezervaci už nelze online přeložit; kontaktujte firmu",
    },
    "booking_reschedule_completed": {
        "en": "A completed visit can't be rescheduled",
        "ru": "Завершённый визит нельзя перенести",
        "cs": "Dokončenou návštěvu nelze přeložit",
    },
    "booking_reschedule_in_progress": {
        "en": "A visit that has already started can't be rescheduled online",
        "ru": "Начавшийся визит нельзя перенести онлайн",
        "cs": "Zahájenou návštěvu nelze online přeložit",
    },
    "booking_reschedule_cancelled": {
        "en": "A cancelled booking can't be rescheduled",
        "ru": "Отменённую запись нельзя перенести",
        "cs": "Zrušenou rezervaci nelze přeložit",
    },
    "booking_reschedule_unavailable": {
        "en": "This booking can't be rescheduled; contact the business",
        "ru": "Эту запись нельзя перенести; свяжитесь с салоном",
        "cs": "Tuto rezervaci nelze přeložit; kontaktujte firmu",
    },
    "booking_reschedule_started": {
        "en": "This visit has already started",
        "ru": "Этот визит уже начался",
        "cs": "Tato návštěva již začala",
    },
    "cannot_cancel_subscription": {
        "en": "This subscription can't be cancelled",
        "ru": "Эту подписку нельзя отменить",
        "cs": "Toto předplatné nelze zrušit",
    },
    "cannot_reactivate_subscription": {
        "en": "This subscription can't be reactivated",
        "ru": "Эту подписку нельзя возобновить",
        "cs": "Toto předplatné nelze obnovit",
    },
    "email_or_phone_required": {
        "en": "Email or phone is required",
        "ru": "Нужен email или телефон",
        "cs": "Je potřeba e-mail nebo telefon",
    },
    "employee_already_fired": {
        "en": "The employee has already been dismissed",
        "ru": "Сотрудник уже уволен",
        "cs": "Zaměstnanec už byl propuštěn",
    },
    "employee_not_found": {
        "en": "Employee not found",
        "ru": "Сотрудник не найден",
        "cs": "Zaměstnanec nenalezen",
    },
    "invalid_2fa_token": {
        "en": "Invalid two-factor code",
        "ru": "Неверный код двухфакторной аутентификации",
        "cs": "Neplatný ověřovací kód",
    },
    "loyalty_level_deleted": {
        "en": "Loyalty level deleted",
        "ru": "Уровень лояльности удалён",
        "cs": "Věrnostní úroveň smazána",
    },
    "loyalty_level_not_found": {
        "en": "Loyalty level not found",
        "ru": "Уровень лояльности не найден",
        "cs": "Věrnostní úroveň nenalezena",
    },
    "loyalty_program_already_exists": {
        "en": "The business already has a loyalty programme",
        "ru": "У бизнеса уже есть программа лояльности",
        "cs": "Firma už má věrnostní program",
    },
    "loyalty_program_deleted": {
        "en": "Loyalty programme deleted",
        "ru": "Программа лояльности удалена",
        "cs": "Věrnostní program smazán",
    },
    "loyalty_program_not_found": {
        "en": "Loyalty programme not found",
        "ru": "Программа лояльности не найдена",
        "cs": "Věrnostní program nenalezen",
    },
    "loyalty_promotion_deleted": {
        "en": "Promotion deleted",
        "ru": "Акция удалена",
        "cs": "Akce smazána",
    },
    "loyalty_promotion_not_found": {
        "en": "Promotion not found",
        "ru": "Акция не найдена",
        "cs": "Akce nenalezena",
    },
    "no_unpaid_salary": {
        "en": "No unpaid salary",
        "ru": "Невыплаченной зарплаты нет",
        "cs": "Žádná nevyplacená mzda",
    },
    "payment_amount_exceeds_remaining": {
        "en": "The amount is more than what's left to pay",
        "ru": "Сумма больше остатка к выплате",
        "cs": "Částka převyšuje zbývající dlužnou částku",
    },
    "payment_amount_invalid": {
        "en": "Invalid payment amount",
        "ru": "Неверная сумма выплаты",
        "cs": "Neplatná částka platby",
    },
    "payment_deleted": {
        "en": "Payment deleted",
        "ru": "Выплата удалена",
        "cs": "Platba smazána",
    },
    "payment_method_required_for_completed_visits": {
        "en": "Payment method is required for a completed paid visit",
        "ru": "Для завершённого платного визита нужен способ оплаты",
        "cs": "U dokončené placené návštěvy je potřeba způsob platby",
    },
    "payment_not_found": {
        "en": "Payment not found",
        "ru": "Выплата не найдена",
        "cs": "Platba nenalezena",
    },
    "phone_or_email_required": {
        "en": "Phone or email is required",
        "ru": "Нужен телефон или email",
        "cs": "Je potřeba telefon nebo e-mail",
    },
    "points_used_successfully": {
        "en": "Points used",
        "ru": "Баллы списаны",
        "cs": "Body uplatněny",
    },
    "relation_deleted": {
        "en": "Link removed",
        "ru": "Связь удалена",
        "cs": "Vazba odstraněna",
    },
    "relation_not_found": {
        "en": "Link not found",
        "ru": "Связь не найдена",
        "cs": "Vazba nenalezena",
    },
    "salary_already_paid": {
        "en": "This salary is already paid",
        "ru": "Эта зарплата уже выплачена",
        "cs": "Tato mzda je už vyplacena",
    },
    "salary_calculation_not_found": {
        "en": "Salary calculation not found",
        "ru": "Расчёт зарплаты не найден",
        "cs": "Výpočet mzdy nenalezen",
    },
    "stripe_subscriptions_must_be_created_via_payment": {
        "en": "Stripe subscriptions are created through checkout",
        "ru": "Подписка Stripe оформляется через оплату",
        "cs": "Předplatné Stripe se zakládá přes platbu",
    },
    "subscription_not_found": {
        "en": "Subscription not found",
        "ru": "Подписка не найдена",
        "cs": "Předplatné nenalezeno",
    },
    "invoice_not_found": {
        "en": "Invoice not found",
        "ru": "Фактура не найдена",
        "cs": "Faktura nenalezena",
    },
    "user_already_exists": {
        "en": "User already exists",
        "ru": "Пользователь уже существует",
        "cs": "Uživatel už existuje",
    },
    "invalid_phone_or_email": {
        "en": "Enter a valid phone number or email",
        "ru": "Укажите корректный телефон или email",
        "cs": "Zadejte platný telefon nebo e-mail",
    },
    "invalid_user_data": {
        "en": "Check the name, phone and email",
        "ru": "Проверьте имя, телефон и email",
        "cs": "Zkontrolujte jméno, telefon a e-mail",
    },
    "user_create_failed": {
        "en": "Could not create the user",
        "ru": "Не удалось создать пользователя",
        "cs": "Uživatele se nepodařilo vytvořit",
    },
    "user_already_has_business": {
        "en": "You already have a business",
        "ru": "У вас уже есть бизнес",
        "cs": "Už máte firmu",
    },
    "qr_access_locked": {
        "en": "Too many wrong codes, access is locked for 30 minutes",
        "ru": "Слишком много неверных кодов, доступ закрыт на 30 минут",
        "cs": "Příliš mnoho chybných kódů, přístup je na 30 minut zablokován",
    },
    "visit_restore_slot_offered": {
        "en": "This time has been offered to a waitlist guest. Wait for their answer or for the offer to expire.",
        "ru": "Это время уже предложено клиенту из листа ожидания. Дождитесь его ответа или окончания срока предложения.",
        "cs": "Tento čas už byl nabídnut hostovi z čekací listiny. Počkejte na jeho odpověď nebo na vypršení nabídky.",
    },
    "time_slot_taken": {
        "en": "This time is already booked for the specialist",
        "ru": "У специалиста уже есть запись на это время",
        "cs": "Specialista má na tento čas už rezervaci",
    },
    "items_required": {
        "en": "A multi-service visit can only change its services through items",
        "ru": "У визита из нескольких услуг состав меняется только через items",
        "cs": "U návštěvy s více službami lze služby měnit jen přes položky",
    },
    "service_duration_required": {
        "en": "Every service in the chain needs a duration",
        "ru": "У каждой услуги в цепочке должна быть длительность",
        "cs": "Každá služba v řetězci musí mít délku",
    },
    "phone_exists": {
        "en": "Phone already registered",
        "ru": "Телефон уже зарегистрирован",
        "cs": "Telefon je již registrován",
    },
    "email_exists": {
        "en": "Email already registered",
        "ru": "Email уже зарегистрирован",
        "cs": "Email je již registrován",
    },
    "invalid_credentials": {
        "en": "Invalid credentials",
        "ru": "Неверные учетные данные",
        "cs": "Neplatné přihlašovací údaje",
    },
    "not_allowed": {
        "en": "Not enough permissions",
        "ru": "Недостаточно прав",
        "cs": "Nedostatečná oprávnění",
    },
    "feature_disabled": {
        "en": "This feature is switched off for the salon. The owner can turn it on in Settings → Features",
        "ru": "Эта функция у салона выключена. Владелец может включить её в «Настройки → Функции»",
        "cs": "Tato funkce je v salonu vypnutá. Majitel ji může zapnout v Nastavení → Funkce",
    },
    "feature_unknown": {
        "en": "There is no such feature",
        "ru": "Такой функции нет",
        "cs": "Taková funkce neexistuje",
    },
    "feature_requires": {
        "en": "Turn on first: {features}",
        "ru": "Сначала включите: {features}",
        "cs": "Nejdřív zapněte: {features}",
    },
    "feature_required_by": {
        "en": "Turn off first, they need it: {features}",
        "ru": "Сначала выключите — им она нужна: {features}",
        "cs": "Nejdřív vypněte, potřebují ji: {features}",
    },
    "invalid_time_range": {
        "en": "Enter valid working hours and breaks, with the end after the start.",
        "ru": "Укажите корректное рабочее время и перерывы: конец должен быть позже начала.",
        "cs": "Zadejte platnou pracovní dobu a přestávky, s koncem po začátku.",
    },
    "date_range_invalid": {
        "en": "The end of the range cannot be earlier than its start",
        "ru": "Конец диапазона не может быть раньше начала",
        "cs": "Konec rozmezí nemůže být dřívější než začátek",
    },
    "client_not_found": {
        "en": "Client not found",
        "ru": "Клиент не найден",
        "cs": "Klient nebyl nalezen",
    },
    "client_note_not_found": {
        "en": "Note not found",
        "ru": "Заметка не найдена",
        "cs": "Poznámka nebyla nalezena",
    },
    "visit_not_found": {
        "en": "Visit not found",
        "ru": "Визит не найден",
        "cs": "Návštěva nebyla nalezena",
    },
    "service_not_found": {
        "en": "Service not found",
        "ru": "Услуга не найдена",
        "cs": "Služba nebyla nalezena",
    },
    "product_not_found": {
        "en": "Product not found",
        "ru": "Товар не найден",
        "cs": "Produkt nebyl nalezen",
    },
    "product_deleted": {
        "en": "Product deleted successfully",
        "ru": "Товар успешно удален",
        "cs": "Produkt byl úspěšně smazán",
    },
    "expense_not_found": {
        "en": "Expense not found",
        "ru": "Расход не найден",
        "cs": "Výdaj nebyl nalezen",
    },
    "expense_deleted": {
        "en": "Expense deleted successfully",
        "ru": "Расход успешно удален",
        "cs": "Výdaj byl úspěšně smazán",
    },
    "category_not_found": {
        "en": "Category not found",
        "ru": "Категория не найдена",
        "cs": "Kategorie nebyla nalezena",
    },
    "category_deleted": {
        "en": "Category deleted successfully",
        "ru": "Категория успешно удалена",
        "cs": "Kategorie byla úspěšně smazána",
    },
    "plan_not_found": {
        "en": "Plan not found",
        "ru": "План не найден",
        "cs": "Plán nebyl nalezen",
    },
    "plan_not_active": {
        "en": "Plan not active",
        "ru": "План не активен",
        "cs": "Plán není aktivní",
    },
    "s3_not_configured": {
        "en": "S3 bucket not configured",
        "ru": "S3 бакет не настроен",
        "cs": "S3 bucket není nastaven",
    },
    "no_slot": {
        "en": "No free slot in next 7 days",
        "ru": "Нет свободного слота в ближайшие 7 дней",
        "cs": "Žádný volný termín v následujících 7 dnech",
    },
    "cannot_create_for_owner": {
        "en": "Cannot create for another owner",
        "ru": "Нельзя создавать для другого владельца",
        "cs": "Nelze vytvořit pro jiného vlastníka",
    },
    "success_created": {
        "en": "Successfully created",
        "ru": "Успешно создано",
        "cs": "Úspěšně vytvořeno",
    },
    "success_updated": {
        "en": "Successfully updated",
        "ru": "Успешно обновлено",
        "cs": "Úspěšně aktualizováno",
    },
    "success_deleted": {
        "en": "Successfully deleted",
        "ru": "Успешно удалено",
        "cs": "Úspěšně smazáno",
    },
    "reminders_sent": {
        "en": "Reminders sent",
        "ru": "Напоминания отправлены",
        "cs": "Připomínky odeslány",
    },
    "invalid_refresh_token": {
        "en": "Invalid refresh token",
        "ru": "Недействительный refresh token",
        "cs": "Neplatný refresh token",
    },
    "refresh_token_not_found": {
        "en": "Refresh token not found",
        "ru": "Refresh token не найден",
        "cs": "Refresh token nebyl nalezen",
    },
    "user_not_found": {
        "en": "User not found",
        "ru": "Пользователь не найден",
        "cs": "Uživatel nebyl nalezen",
    },
    "forbidden": {
        "en": "Forbidden",
        "ru": "Запрещено",
        "cs": "Zakázáno",
    },
    "logout_success": {
        "en": "Successfully logged out",
        "ru": "Успешный выход",
        "cs": "Úspěšně odhlášeno",
    },
    "logout_all_success": {
        "en": "Successfully logged out from all devices",
        "ru": "Успешный выход со всех устройств",
        "cs": "Úspěšně odhlášeno ze všech zařízení",
    },
    "account_unlocked": {
        "en": "Account unlocked successfully",
        "ru": "Аккаунт успешно разблокирован",
        "cs": "Účet byl úspěšně odemčen",
    },
    "account_locked": {
        "en": "Account is locked due to too many failed login attempts",
        "ru": "Аккаунт заблокирован из-за слишком многих неудачных попыток входа",
        "cs": "Účet je zablokován kvůli příliš mnoha neúspěšným pokusům o přihlášení",
    },
    "password_weak": {
        "en": "Password does not meet security requirements",
        "ru": "Пароль не соответствует требованиям безопасности",
        "cs": "Heslo nesplňuje bezpečnostní požadavky",
    },
    "invalid_phone_format": {
        "en": "Invalid phone number format. Use international format (e.g., +1234567890)",
        "ru": "Неверный формат номера телефона. Используйте международный формат (например, +1234567890)",
        "cs": "Neplatný formát telefonního čísla. Použijte mezinárodní formát (např. +1234567890)",
    },
    "invalid_qr_code": {
        "en": "Invalid QR code",
        "ru": "Неверный QR-код",
        "cs": "Neplatný QR kód",
    },
    "invalid_password": {
        "en": "Invalid password",
        "ru": "Неверный пароль",
        "cs": "Neplatné heslo",
    },
    "invalid_report_type": {
        "en": "Invalid report type",
        "ru": "Неверный тип отчета",
        "cs": "Neplatný typ zprávy",
    },
    "specialist_profile_not_found": {
        "en": "Specialist profile not found",
        "ru": "Профиль специалиста не найден",
        "cs": "Profil specialisty nebyl nalezen",
    },
    "profile_already_exists": {
        "en": "Profile already exists for this user",
        "ru": "Профиль уже существует для этого пользователя",
        "cs": "Profil již existuje pro tohoto uživatele",
    },
    "user_not_specialist": {
        "en": "User is not a specialist",
        "ru": "Пользователь не является специалистом",
        "cs": "Uživatel není specialista",
    },
    "category_beauty": {
        "en": "Beauty",
        "ru": "Красота",
        "cs": "Krása",
    },
    "category_wellness": {
        "en": "Wellness",
        "ru": "Велнес",
        "cs": "Wellness",
    },
    "category_healthcare": {
        "en": "Healthcare",
        "ru": "Здравоохранение",
        "cs": "Zdravotní péče",
    },
    "gift_shop_unavailable": {
        "en": "This gift shop is unavailable",
        "ru": "Этот магазин подарочных сертификатов недоступен",
        "cs": "Tento obchod s dárkovými poukazy není dostupný",
    },
    "gift_offer_not_found": {
        "en": "Gift offer not found",
        "ru": "Предложение сертификата не найдено",
        "cs": "Nabídka dárkového poukazu nebyla nalezena",
    },
    "gift_offer_unavailable": {
        "en": "This gift offer is no longer on sale",
        "ru": "Это предложение больше не продаётся",
        "cs": "Tato nabídka již není v prodeji",
    },
    "gift_code_invalid": {
        "en": "This gift code is unknown in this salon",
        "ru": "Этот подарочный код неизвестен в этом салоне",
        "cs": "Tento dárkový kód v tomto salonu neexistuje",
    },
    "gift_not_found": {
        "en": "This gift order or certificate is unavailable",
        "ru": "Этот заказ или сертификат недоступен",
        "cs": "Tato objednávka nebo poukaz není dostupný",
    },
    "gift_redemption_not_found": {
        "en": "This redemption was not found",
        "ru": "Списание не найдено",
        "cs": "Čerpání nebylo nalezeno",
    },
    "gift_package_quote_review": {
        "en": "Review the stored visit price, currency and package service coverage before redeeming a unit.",
        "ru": "Проверьте сохранённую положительную цену, валюту визита и услуги пакета перед списанием посещения.",
        "cs": "Před čerpáním návštěvy zkontrolujte uloženou kladnou cenu, měnu a služby balíčku.",
    },
    "gift_visit_invalid": {
        "en": "Choose a visit of this salon with a positive price",
        "ru": "Выберите визит этого салона с положительной стоимостью",
        "cs": "Vyberte návštěvu tohoto salonu s kladnou cenou",
    },
    "gift_request_conflict": {
        "en": "This retry key was already used for another gift operation",
        "ru": "Этот ключ повтора уже использован для другой операции с сертификатом",
        "cs": "Tento klíč opakování byl již použit pro jinou operaci s poukazem",
    },
    "gift_expired": {
        "en": "This certificate has expired",
        "ru": "Срок действия сертификата истёк",
        "cs": "Platnost poukazu vypršela",
    },
    "gift_insufficient_balance": {
        "en": "Not enough balance for this amount",
        "ru": "Недостаточно остатка для этой суммы",
        "cs": "Na tuto částku není dostatečný zůstatek",
    },
    "gift_currency_mismatch": {
        "en": "The certificate, visit and previous redemptions must use the same known currency. Ask the salon to review the payment.",
        "ru": "Валюта сертификата, визита и прежних списаний должна быть известна и совпадать. Обратитесь в салон для проверки расчёта.",
        "cs": "Měna poukazu, návštěvy i předchozích čerpání musí být známá a stejná. Požádejte salon o kontrolu platby.",
    },
    "gift_scope_mismatch": {
        "en": "This certificate does not cover the services in the visit",
        "ru": "Сертификат не покрывает услуги этого визита",
        "cs": "Poukaz nepokrývá služby této návštěvy",
    },
    "gift_service_invalid": {
        "en": "Choose services of this salon only",
        "ru": "Выберите только услуги этого салона",
        "cs": "Vyberte pouze služby tohoto salonu",
    },
    "telegram_bot_unavailable": {
        "en": "The Telegram bot is not set up on this server",
        "ru": "Telegram-бот на этом сервере не настроен",
        "cs": "Telegram bot na tomto serveru není nastaven",
    },
    "payments_connect_unavailable": {
        "en": "Card payments through Stripe are not available on this server",
        "ru": "Оплата картой через Stripe на этом сервере недоступна",
        "cs": "Platby kartou přes Stripe nejsou na tomto serveru dostupné",
    },
    "channel_keys_unavailable": {
        "en": "Channel keys can't be saved on this server yet",
        "ru": "На этом сервере пока нельзя сохранить ключи каналов",
        "cs": "Klíče kanálů na tomto serveru zatím nelze uložit",
    },
    "channel_test_subject": {
        "en": "Xtrix: test message",
        "ru": "Xtrix: проверочное сообщение",
        "cs": "Xtrix: testovací zpráva",
    },
    "channel_test_text": {
        "en": "Your salon's channel works: this message went out with the salon's own keys.",
        "ru": "Канал салона работает: это сообщение ушло с ключами самого салона.",
        "cs": "Kanál salonu funguje: tato zpráva odešla s vlastními klíči salonu.",
    },
    "salon_telegram_unavailable": {
        "en": "This salon does not send messages in Telegram",
        "ru": "Этот салон не присылает сообщения в Telegram",
        "cs": "Tento salon neposílá zprávy přes Telegram",
    },
    "channel_account_not_found": {
        "en": "Channel account not found",
        "ru": "Подключение канала не найдено",
        "cs": "Připojení kanálu nebylo nalezeno",
    },
    "payments_connect_failed": {
        "en": "Stripe did not answer. Try again in a minute",
        "ru": "Stripe не ответил. Попробуйте через минуту",
        "cs": "Stripe neodpověděl. Zkuste to za minutu",
    },
    "telegram_not_linked": {
        "en": "Link your Telegram chat first",
        "ru": "Сначала привяжите чат Telegram",
        "cs": "Nejdřív propojte chat Telegramu",
    },
    "telegram_login_codes_on": {
        "en": "Login codes come to this chat. Turn them off first",
        "ru": "В этот чат приходят коды входа. Сначала выключите их",
        "cs": "Do tohoto chatu chodí přihlašovací kódy. Nejdřív je vypněte",
    },
    "telegram_code_invalid": {
        "en": "The code is wrong or has expired. Ask the bot for a new one",
        "ru": "Код неверный или устарел. Запросите новый",
        "cs": "Kód je chybný nebo vypršel. Vyžádejte si nový",
    },
    "gift_payment_unavailable": {
        "en": "Gift checkout is temporarily unavailable",
        "ru": "Оплата сертификата временно недоступна",
        "cs": "Platba dárkového poukazu je dočasně nedostupná",
    },
    "gift_face_value_required": {
        "en": "A money certificate needs a face value",
        "ru": "Денежному сертификату нужен номинал",
        "cs": "Peněžní poukaz potřebuje nominální hodnotu",
    },
    "gift_visits_required": {
        "en": "A visit package needs a visit count",
        "ru": "Пакету посещений нужно количество визитов",
        "cs": "Balíček návštěv potřebuje počet návštěv",
    },
    "gift_units_mixed": {
        "en": "A certificate carries either money or visits, not both",
        "ru": "Сертификат содержит либо деньги, либо посещения, но не оба",
        "cs": "Poukaz obsahuje buď peníze, nebo návštěvy, ne obojí",
    },
    "processing_consent_required": {
        "en": "Personal data processing consent is required",
        "ru": "Нужно согласие на обработку персональных данных",
        "cs": "Je vyžadován souhlas se zpracováním osobních údajů",
    },
    "campaign_not_found": {
        "en": "Campaign not found",
        "ru": "Кампания не найдена",
        "cs": "Kampaň nenalezena",
    },
    "campaign_preview_stale": {
        "en": "The campaign or its audience changed after the preview. Check the preview again",
        "ru": "После предпросмотра изменились текст или аудитория. Проверьте предпросмотр ещё раз",
        "cs": "Po náhledu se změnil text nebo publikum. Zkontrolujte náhled znovu",
    },
    "campaign_locked": {
        "en": "This campaign can no longer be changed",
        "ru": "Эту кампанию больше нельзя изменить",
        "cs": "Tuto kampaň už nelze změnit",
    },
    "campaign_empty_audience": {
        "en": "No subscribed clients match this segment",
        "ru": "В этом сегменте нет клиентов с согласием",
        "cs": "V tomto segmentu nejsou klienti se souhlasem",
    },
    "campaign_too_many_recipients": {
        "en": "Too many recipients for one campaign",
        "ru": "Слишком много получателей для одной кампании",
        "cs": "Pro jednu kampaň je příliš mnoho příjemců",
    },
    "campaign_not_confirmed": {
        "en": "Confirm the campaign before sending",
        "ru": "Подтвердите кампанию перед отправкой",
        "cs": "Před odesláním kampaň potvrďte",
    },
    "campaign_not_sendable": {
        "en": "This campaign cannot be sent in its current state",
        "ru": "Кампанию нельзя отправить в текущем статусе",
        "cs": "Kampaň v tomto stavu nelze odeslat",
    },
    "campaign_notifications_disabled": {
        "en": "Client notifications are turned off for this business",
        "ru": "Уведомления клиентам в этом бизнесе выключены",
        "cs": "Upozornění klientům jsou v této firmě vypnutá",
    },
    "campaign_provider_not_ready": {
        "en": "The email provider is not connected yet",
        "ru": "Email-провайдер ещё не подключён",
        "cs": "E-mailový poskytovatel ještě není připojen",
    },
    "campaign_already_sent": {
        "en": "This campaign has already been sent",
        "ru": "Эта кампания уже отправлена",
        "cs": "Tato kampaň už byla odeslána",
    },
    "campaign_body_required": {
        "en": "Write the message text",
        "ru": "Напишите текст сообщения",
        "cs": "Napište text zprávy",
    },
    "invalid_unsubscribe_token": {
        "en": "This unsubscribe link is invalid",
        "ru": "Эта ссылка отписки недействительна",
        "cs": "Tento odhlašovací odkaz je neplatný",
    },
    "marketing_consent_not_found": {
        "en": "This client has no marketing consent on record",
        "ru": "У этого клиента нет записи о маркетинговом согласии",
        "cs": "U tohoto klienta není záznam o marketingovém souhlasu",
    },
    "import_file_too_large": {
        "en": "The file is larger than 10 MB",
        "ru": "Файл больше 10 МБ",
        "cs": "Soubor je větší než 10 MB",
    },
    "import_file_type": {
        "en": "Only .csv and .xlsx files are supported",
        "ru": "Поддерживаются только файлы .csv и .xlsx",
        "cs": "Podporují se pouze soubory .csv a .xlsx",
    },
    "import_file_empty": {
        "en": "The file has no rows to import",
        "ru": "В файле нет строк для импорта",
        "cs": "Soubor neobsahuje žádné řádky k importu",
    },
    "import_too_many_rows": {
        "en": "The file has more than 5000 rows",
        "ru": "В файле больше 5000 строк",
        "cs": "Soubor má více než 5000 řádků",
    },
    "import_too_many_columns": {
        "en": "The file has more than 50 columns",
        "ru": "В файле больше 50 столбцов",
        "cs": "Soubor má více než 50 sloupců",
    },
    "import_duplicate_headers": {
        "en": "Two columns have the same name",
        "ru": "Два столбца называются одинаково",
        "cs": "Dva sloupce mají stejný název",
    },
    "import_empty_header": {
        "en": "Every column needs a name in the first row",
        "ru": "У каждого столбца должно быть название в первой строке",
        "cs": "Každý sloupec musí mít v prvním řádku název",
    },
    "import_formula_not_allowed": {
        "en": "Formulas are not allowed in the import file",
        "ru": "Формулы в файле импорта не разрешены",
        "cs": "Vzorce nejsou v importovaném souboru povoleny",
    },
    "import_macros_not_allowed": {
        "en": "Files with macros are not allowed",
        "ru": "Файлы с макросами не разрешены",
        "cs": "Soubory s makry nejsou povoleny",
    },
    "import_malformed_file": {
        "en": "The file could not be read as CSV or XLSX",
        "ru": "Не удалось прочитать файл как CSV или XLSX",
        "cs": "Soubor se nepodařilo přečíst jako CSV nebo XLSX",
    },
    "import_encoding": {
        "en": "Save the CSV file as UTF-8 and try again",
        "ru": "Сохраните CSV в кодировке UTF-8 и повторите",
        "cs": "Uložte CSV v kódování UTF-8 a zkuste to znovu",
    },
    "import_mapping_required": {
        "en": "Map at least the client name column",
        "ru": "Сопоставьте хотя бы столбец с именем клиента",
        "cs": "Namapujte alespoň sloupec se jménem klienta",
    },
    "import_mapping_required_field": {
        "en": "The client name column is required",
        "ru": "Столбец с именем клиента обязателен",
        "cs": "Sloupec se jménem klienta je povinný",
    },
    "import_mapping_unknown_field": {
        "en": "The mapping contains an unknown field",
        "ru": "В сопоставлении есть неизвестное поле",
        "cs": "Mapování obsahuje neznámé pole",
    },
    "import_mapping_unknown_column": {
        "en": "The mapping points at a column that is not in this file",
        "ru": "Сопоставление указывает на столбец, которого нет в файле",
        "cs": "Mapování odkazuje na sloupec, který v souboru není",
    },
    "import_mapping_duplicate_column": {
        "en": "One column is mapped to more than one field",
        "ru": "Один столбец сопоставлен нескольким полям",
        "cs": "Jeden sloupec je namapován na více polí",
    },
    "import_source_exists": {
        "en": "This file has already been uploaded",
        "ru": "Этот файл уже загружен",
        "cs": "Tento soubor už byl nahrán",
    },
    "import_batch_not_found": {
        "en": "Import batch not found",
        "ru": "Пакет импорта не найден",
        "cs": "Dávka importu nebyla nalezena",
    },
    "import_batch_locked": {
        "en": "This import batch can no longer be changed",
        "ru": "Этот пакет импорта больше нельзя изменить",
        "cs": "Tuto dávku importu už nelze změnit",
    },
    "import_source_expired": {
        "en": "The source file expired. Upload the same file again to change the mapping or preview.",
        "ru": "Срок хранения исходного файла истёк. Загрузите тот же файл снова, чтобы изменить сопоставление или предпросмотр.",
        "cs": "Platnost zdrojového souboru vypršela. Pro změnu mapování nebo náhledu nahrajte stejný soubor znovu.",
    },
    "import_preview_required": {
        "en": "Build a preview before confirming the import",
        "ru": "Сначала постройте предпросмотр импорта",
        "cs": "Nejprve vytvořte náhled importu",
    },
    "import_preview_outdated": {
        "en": "The file, mapping or duplicate policy changed; build a new preview",
        "ru": "Файл, сопоставление или политика дублей изменились; постройте новый предпросмотр",
        "cs": "Soubor, mapování nebo pravidlo duplicit se změnily; vytvořte nový náhled",
    },
    "visit_no_show_not_started": {
        "en": "A visit can be marked as a no-show only once its start time has passed",
        "ru": "Неявку можно отметить только после времени начала визита",
        "cs": "Nedostavení lze označit až po čase začátku návštěvy",
    },
    "visit_no_show_status": {
        "en": "Only a planned or ongoing visit can be marked as a no-show",
        "ru": "Неявку можно отметить только у запланированного или идущего визита",
        "cs": "Nedostavení lze označit jen u plánované nebo probíhající návštěvy",
    },
    "visit_late_cancel_not_cancelled": {
        "en": "Only a cancelled visit can be a late cancellation",
        "ru": "Поздней отменой может быть только отменённый визит",
        "cs": "Pozdním zrušením může být jen zrušená návštěva",
    },
    "public_booking_client_blocked": {
        "en": "We can't take this booking online. Please contact the salon directly and they will book you in.",
        "ru": "Эту запись нельзя оформить онлайн. Пожалуйста, свяжитесь с салоном напрямую — вас запишут.",
        "cs": "Tuto rezervaci nelze vytvořit online. Kontaktujte prosím salon přímo, rádi vás objednají.",
    },
    "client_no_show_warning": {
        "en": "This client has missed visits without notice. Check the client card before booking.",
        "ru": "Этот клиент пропускал визиты без предупреждения. Проверьте карточку клиента перед записью.",
        "cs": "Tento klient nepřišel na návštěvy bez omluvy. Před objednáním zkontrolujte kartu klienta.",
    },
    "product_barcode_taken": {
        "en": "Another product in your salon already has this barcode",
        "ru": "Этот штрихкод уже есть у другого товара в вашем салоне",
        "cs": "Tento čárový kód už má jiný produkt ve vašem salonu",
    },
    "import_in_progress": {
        "en": "This import is already running",
        "ru": "Этот импорт уже выполняется",
        "cs": "Tento import již probíhá",
    },
}
def normalize_locale(locale: str | None) -> str:
    if not locale:
        return "en"
    locale = locale.split(",")[0].split("-")[0].lower()
    # Czech is "cs" (cs-CZ in browsers); "cz" is the code old web and mobile builds still send
    if locale == "cz":
        locale = "cs"
    return locale if locale in SUPPORTED_LOCALES else "en"
def language_code(value: str | None, default: str = "en") -> str:
    """A stored or sent language as one of ours; "cz" from old builds is Czech, anything else the default."""
    code = (value or "").strip().lower()
    code = "cs" if code == "cz" else code
    return code if code in SUPPORTED_LOCALES else default


def _(key: str, locale: str | None = None) -> str:
    loc = normalize_locale(locale)
    return messages.get(key, {}).get(loc, messages.get(key, {}).get("en", key))
