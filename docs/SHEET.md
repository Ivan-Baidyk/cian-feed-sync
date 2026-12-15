# Структура листа и маппинг

Сервис читает Google-таблицу (лист `SHEET_NAME`, по умолчанию «Прайс с индикаторами»)
и пишет строки в схему `cian`. Маппинг колонок задаётся файлом `app/mapping.json`
(шаблон — `app/mapping.example.json`). Колонки сопоставляются **по заголовкам**,
а не по номеру: лист может менять порядок столбцов.

## Правила

- первая строка — заголовки;
- одна строка = один объект (квартира);
- обязательные колонки: `Квартира №`, `Этаж`, `Комнат`, `Площадь, м2`, `Статус`, `Стоимость`;
- `external_id` берётся из `app/legacy_map.json` (если есть сопоставление номера квартиры
  с внешним ID), иначе генерируется как `{prefix}{номер}` из `external_id` в маппинге;
- если заголовок в листе отсутствует, поле просто не заполняется (с предупреждением
  при необходимости); отсутствие обязательной колонки — ошибка строки.

## Колонки листа → поля БД

### Объект (таблица `cian.units`)

| Колонка листа | Поле БД | Примечание |
|---|---|---|
| Квартира № | `apartment_number` | обязательная |
| Площадь, м2 | `area_total` | число, `87,1` → 87.1 |
| Подъезд № | `entrance` | |
| Номер на площадке | `position_on_floor` | |
| Этаж | `floor` | обязательная |
| Вид из окна | `view_from_window` | текст как в листе |
| Комнат | `rooms` | 0–7 (0 — студия, 7 — свободная планировка) |
| Кривой угол | `is_corner` | флаг Да/Нет |
| Балкон/ Лоджия | `balcony_type` | |
| Отделка | `decoration` | `без отделки`→none, `предчистовая`→prefinish, `чистовая`→finish, `дизайнерская`→designer |
| Гостевой санузел | `has_guest_wc` | флаг |
| Перепланировка | `redevelopment` | |
| Напротив лифта | `is_opposite_lift` | флаг |
| Стоимость 1 кв.м. | `base_price_per_sqm` | базовая цена за м² |
| Стоимость | `base_price` | базовая цена (без акции), обязательная |
| Акция | `promo_text`, `promo_percent` | и текст, и число |
| Статус | `status` | `В продаже`→free, `Бронь`→booked, `Продана`→sold, `2 очередь`→second_phase |
| Выгода | `benefit_amount` | |
| Акция ипотека | `mortgage_promo_text`, `mortgage_promo_percent` | |
| Жилая площадь, м2 | `area_living` | |
| Свободная планировка | `is_free_layout` | флаг |
| Пентхаус | `is_penthouse` | флаг |
| Площадь комнат | `area_rooms_raw` | например `29,3-15,8` |
| Площадь кухни | `area_kitchen` | |
| Количество лоджий | `loggias`, `loggias_raw` | число и текст («Терраса») |
| Количество балконов | `balconies` | |
| Куда выходят окна | `windows_view` | |
| Количество раздельных санузлов | `wc_separate` | |
| Количество совместных санузлов | `wc_combined` | |
| Ипотека | `mortgage_allowed` | непустое значение → true |
| Тип продажи | `sale_type_raw`, `sale_type` | сырое значение хранится всегда; `sale_type` только для допустимых Циан значений |
| Тип планировки | `layout_type` | |
| Номер секции | `section` | |
| Площадь балконов / лоджий | `area_balcony` | |
| Площадь без балконов / лоджий | `area_without_balcony` | |
| Описание квартиры | `description` | 15–3000 символов (иначе ошибка/предупреждение) |
| Стоимость предчистовой | `finish_surcharge_pre` | надбавка, руб. |
| Стоимость чистовой | `finish_surcharge_full` | надбавка, руб. |
| Цена м с предчистовой | `finish_price_per_sqm_pre` | |
| Цена м с чистовой | `finish_price_per_sqm_full` | |
| В подарок | `gift` | |
| Особенности квартир | `features` + `unit_features` | `код,Название;код,Название` |

### Цены (таблица `cian.unit_prices`)

| Колонка листа | Код способа оплаты |
|---|---|
| Стоимость квартиры (фолбэк — Стоимость) | `cash`, базовая цена (`is_base`) |
| Цена кв. м | цена за м² для `cash` |
| Стоимость ипотека | `mortgage_developer` |
| Цена кв. м ипотека | цена за м² для `mortgage_developer` |
| Стоимость рассрочка | `installment` (если колонка появится) |

`discount_percent` считается от колонки «Стоимость» (базовой цены).

### Дом и ЖК (таблицы `cian.jk`, `cian.buildings`)

Задаются либо в секции `building` файла `mapping.json` (статические), либо берутся
из колонок листа, перечисленных в `building_columns`:

| Поле | Колонка листа |
|---|---|
| `jk_name` | Название ЖК |
| `address` | Адрес дома |
| `house_name` | Название дома |
| `floors_count` | Количество этажей в здании |
| `passenger_lifts` | Количество пассажирских лифтов |
| `cargo_lifts` | Количество грузовых лифтов |
| `completion_quarter` / `completion_year` | Срок сдачи: квартал, год |
| `building_state` / `is_complete` | Стадия строительства дома |
| `parking_type` | Парковка |
| `material_type` | Тип дома |

Значения справочников задаются в `parking_map` и `material_map` секции `building_columns`.

## Пример mapping.json (фрагмент)

```json
{
  "building": {
    "jk_cian_id": 12345,
    "jk_name": "Example Residential Complex",
    "house_cian_id": 67890,
    "house_name": "Building 1",
    "sales_phone": "+7XXXXXXXXXX"
  },
  "columns": [
    {"header": "Квартира №", "field": "apartment_number", "type": "str", "required": true},
    {"header": "Стоимость", "field": "base_price", "type": "money", "required": true},
    {"header": "Статус", "field": "status", "type": "str", "required": true,
     "map": {"В продаже": "free", "Бронь": "booked", "Продана": "sold", "2 очередь": "second_phase"}}
  ],
  "prices": [
    {"code": "cash", "header": "Стоимость квартиры", "fallback_header": "Стоимость",
     "per_sqm_header": "Цена кв. м", "is_base": true},
    {"code": "mortgage_developer", "header": "Стоимость ипотека"}
  ]
}
```

Типы значений: `str`, `int`, `decimal`, `money`, `flag` (Да/Нет), `presence` (непустое → true).
