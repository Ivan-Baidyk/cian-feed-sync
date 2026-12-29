# XML-фид Циан (`newBuildingFlatSale`)

> Сервис уже собирает и другие форматы: Яндекс, Авито, коммерческие фиды,
> ДомКлик, ДОМ.РФ и CSV. Общая картина и список таргетов — в
> [FEEDS.md](FEEDS.md).

Сборщик встроен в `cian-sync`: после каждого синка Google Sheets → Postgres сервис
пересобирает XML-фид Циан из базы и публикует его атомарно на диск.

## Запуск

- После каждого синка (планировщик раз в `SYNC_INTERVAL_MINUTES`, по умолчанию 15 минут).
- При старте: сначала синк, затем сборка фида.
- Вручную:
  - `POST /feed/build` с заголовком `X-API-Key`;
  - `GET /feed/preview` — XML в ответе без записи файла (закрыт ключом).
- Переменные:

```env
FEED_ENABLED=1
FEED_TARGET_CODE=cian
FEED_ROOT=/srv/feeds
FEED_OUTPUT_PATH=/srv/feeds/cian/river-house.xml
FEED_MIN_OBJECTS=1
# FEED_XSD_PATH=/opt/cian/feed/newBuildingFlatSale.xsd
```

Каталог для файла должен быть смонтирован в контейнер (например,
`/srv/feeds:/srv/feeds`).

## Источник данных

Берутся строки `cian.units` со статусами `free`/`booked`, у которых есть базовая цена,
данные ЖК/корпуса и SaleType. Заголовки/константы Циан — в `cian.feed_targets.settings`
для `code='cian'`:

```json
{
  "address": "<полный адрес, как на Яндекс Картах>",
  "developer": "<название застройщика>",
  "sales_phone": "+7XXXXXXXXXX",
  "currency": "RUB",
  "statuses": {"free": "free", "booked": "booked", "sold": "exclude"},
  "require_media": true,
  "allowed_video_hosts": ["vk.com", "vkvideo.ru", "rutube.ru"]
}
```

- `require_media=true` — объекты без пригодных JPG/PNG/GIF-изображений не попадают в фид.
  Это отсекает новые квартиры без фото/планировок; после загрузки медиа они появятся
  автоматически.
- `statuses` — маппинг статусов БД в Booking.Status Циан; `sold`/`second_phase`
  в фид не попадают.

## SaleType

Справочник — `cian.sale_types` (raw → cian_code). Для договора купли-продажи
в сданном доме используется `ДКП → free` (миграция `008_cian_feed.sql`).
Если значение не смаплено, объект пропускается с причиной в логе, чтобы не
публиковать невалидный SaleType.

## Медиа

- `LayoutPhoto` — растровая планировка (JPG/JPEG/PNG/GIF); SVG-планировки сайта
  в фид не идут. Приоритет: `is_default`, затем Profitbase-планировка.
- `Photos` — остальные растровые изображения: сначала фото объекта (`realtyObject`),
  затем изображения дома (`building`) и дополнительные варианты планировок.
- Всего в объявлении не более 50 изображений (LayoutPhoto входит в лимит).
- `IsDefault=1` ставится только у одного изображения (у LayoutPhoto, либо у первого
  фото, если планировки нет).
- Видео допускается только с VK/RUTUBE (по требованиям Циан). Текущие YouTube-ссылки
  из БД не выгружаются.

### Изображения на корпоративном сервере

- `FEED_IMAGE_ROOT` — локальный корень зеркала на VM (по умолчанию
  `/srv/feeds/images`).
- `FEED_IMAGE_BASE_URL` — публичный базовый URL (например
  `https://feed.river-house.ru/images`).
- Файл из БД `https://host/path` превращается в
  `https://feed.river-house.ru/images/host/path`; файлы лежат в
  `/srv/feeds/images/host/path`.
- В фид попадают только изображения, которые реально есть в `FEED_IMAGE_ROOT`.
  Если файла нет, изображение пропускается; при `require_media=true` объект без
  оставшихся изображений не публикуется. Это защищает фид от битых ссылок.
- Отдельный сервис `media-mirror` (в `docker-compose.yml`, `network_mode: host`)
  раз в 5 минут читает `cian.unit_photos`, докачивает отсутствующие файлы и пишет
  их атомарно. Отдельный network нужен потому, что у контейнера `cian-sync` нет
  прямого доступа к внешним источникам изображений.
- Nginx VM отдаёт `/images/` из `/srv/feeds`; публичный URL должен быть доступен
  по HTTPS с валидным сертификатом.

## Цены

- `BargainTerms/Price` — базовая цена (Оплата 100%).
- `AdditionalPrices` добавляются только для цен с `PurchaseMethodId` (обязателен для
  ипотеки/рассрочки) либо для `bankMortgage`. Если `purchase_method_id` нет, вариант
  цены не выгружается, чтобы фид не был отклонён.
- `MortgageAllowed` переносится из БД.

## Описание и проверки

Перед записью выполняются проверки по публичным требованиям Циан:

- обязательные поля: Category, Description, Address, ExternalId, FlatRoomsCount,
  Phones/PhoneSchema/CountryCode/Number, TotalArea, FloorNumber, JKSchema/Id,
  JKSchema/House/Id, Building/FloorsCount, BargainTerms/Price, SaleType;
- `Description` 15..3000 символов; удаляются HTML-теги, `&`, `№`, `/`, `\`,
  нормализуются `«»` и тире, схлопываются пустые строки;
- уникальность `ExternalId`;
- `FlatRoomsCount` ∈ {1..7,9}; суммарно не более 50 изображений; ровно один IsDefault;
- `SaleType`/`Booking.Status`/`Decoration`/`WindowsViewType` — из допустимых значений;
- непустой фид (`FEED_MIN_OBJECTS`); при ошибке старый файл не перезаписывается.

Официальный XSD с сайта Циан закрыт капчей и не поставляется в репозитории; проверка
выполняется встроенным валидатором требований. При наличии официального XSD задайте
`FEED_XSD_PATH` и установите `lxml` — тогда выполнится и XSD-валидация.

## Атомарная запись и журнал

- запись: временный файл в том же каталоге → `fsync` → `os.replace()`;
- если содержимое совпадает с текущим файлом, файл не перезаписывается (не меняется mtime);
- каждая попытка (успех/ошибка) пишется в `cian.feed_exports`
  (`objects_count, bytes, sha256, file_path, xsd_valid, status, target_code, error`);
- `GET /health` показывает последний экспорт и файл на диске.

## Эксплуатирование

- Пустой фид не публикуется.
- Площадка забирает файл сама; полный снимок.
- При исчезновении квартиры из выборки (статус sold / нет медиа) она исчезает из XML
  и снимается площадкой.
- Публичный URL настраивается отдельно (nginx/домен); файл лежит по
  `FEED_OUTPUT_PATH` (`/srv/feeds/cian/river-house.xml`).
