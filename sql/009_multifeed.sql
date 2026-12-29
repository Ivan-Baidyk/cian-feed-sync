-- Подготовка БД к самостоятельной генерации фидов Яндекс, Авито, ДомКлик
-- и коммерческих фидов. Данные наполняются скриптом импорта из выгрузок.
BEGIN;

ALTER TABLE cian.units
    ADD COLUMN IF NOT EXISTS room_type text,
    ADD COLUMN IF NOT EXISTS object_type text,
    ADD COLUMN IF NOT EXISTS commercial_type text,
    ADD COLUMN IF NOT EXISTS speciality text,
    ADD COLUMN IF NOT EXISTS title text,
    ADD COLUMN IF NOT EXISTS price_type text,
    ADD COLUMN IF NOT EXISTS entrance text,
    ADD COLUMN IF NOT EXISTS layout text,
    ADD COLUMN IF NOT EXISTS object_parking_type text,
    ADD COLUMN IF NOT EXISTS vat_type text,
    ADD COLUMN IF NOT EXISTS building_type text,
    ADD COLUMN IF NOT EXISTS transaction_type text,
    ADD COLUMN IF NOT EXISTS property_rights text,
    ADD COLUMN IF NOT EXISTS building_floors_count integer;

COMMENT ON COLUMN cian.units.room_type IS 'Тип комнат (Изолированная, Смежная и т.п.) — Авито RoomType, CSV';
COMMENT ON COLUMN cian.units.object_type IS 'Тип объекта Авито (Помещение свободного назначения)';
COMMENT ON COLUMN cian.units.commercial_type IS 'Тип коммерции Яндекса (free purpose)';
COMMENT ON COLUMN cian.units.speciality IS 'Назначение объекта Циан (Свободное назначение)';
COMMENT ON COLUMN cian.units.title IS 'Заголовок объявления Авито';
COMMENT ON COLUMN cian.units.price_type IS 'Тип цены Авито (за все)';
COMMENT ON COLUMN cian.units.entrance IS 'Вход Авито (С улицы)';
COMMENT ON COLUMN cian.units.layout IS 'Планировка Авито (Открытая)';
COMMENT ON COLUMN cian.units.object_parking_type IS 'Парковка конкретного объекта (В здании)';
COMMENT ON COLUMN cian.units.vat_type IS 'НДС Циан (included)';
COMMENT ON COLUMN cian.units.building_type IS 'Тип здания Авито (Жилой дом)';
COMMENT ON COLUMN cian.units.transaction_type IS 'Тип сделки Авито (Продажа)';
COMMENT ON COLUMN cian.units.property_rights IS 'Право собственности Авито';
COMMENT ON COLUMN cian.units.building_floors_count IS 'Этажность для коммерческого объекта, если отличается от здания';

INSERT INTO cian.feed_targets (code, title, url_path, enabled, settings)
VALUES
    ('cian_commercial', 'Циан (коммерция)', '/cian-commercial/river-house.xml', true, '{}'::jsonb),
    ('yandex_commercial', 'Яндекс (коммерция)', '/yandex-commercial/river-house.xml', true, '{}'::jsonb)
ON CONFLICT (code) DO NOTHING;

-- Идентификаторы ЖК и корпуса в ДомКлик.
INSERT INTO cian.feed_target_ids (target_code, entity_type, entity_id, platform_id)
SELECT 'domclick', 'jk', j.id, '117268'
FROM cian.jk j
WHERE j.cian_jk_id = 6616
LIMIT 1
ON CONFLICT (target_code, entity_type, entity_id)
DO UPDATE SET platform_id = EXCLUDED.platform_id;

INSERT INTO cian.feed_target_ids (target_code, entity_type, entity_id, platform_id)
SELECT 'domclick', 'building', b.id, '168756'
FROM cian.buildings b
WHERE b.cian_house_id = 48483
LIMIT 1
ON CONFLICT (target_code, entity_type, entity_id)
DO UPDATE SET platform_id = EXCLUDED.platform_id;

-- Коммерческие объекты Яндекса привязаны к тому же дому, что и квартиры.
INSERT INTO cian.feed_target_ids (target_code, entity_type, entity_id, platform_id)
SELECT 'yandex_commercial', 'building', b.id, '915263'
FROM cian.buildings b
WHERE b.cian_house_id = 48483
LIMIT 1
ON CONFLICT (target_code, entity_type, entity_id)
DO UPDATE SET platform_id = EXCLUDED.platform_id;

COMMIT;
