-- CSV-таблица подрядчика: сохраняем исходные 103 колонки в units.source_csv,
-- чтобы генерировать аналогичную выгрузку из БД.
ALTER TABLE cian.units
    ADD COLUMN IF NOT EXISTS source_csv jsonb;

COMMENT ON COLUMN cian.units.source_csv IS 'Исходная строка CSV-таблицы подрядчика (103 колонки)';

INSERT INTO cian.feed_targets (code, title, url_path, enabled, settings)
VALUES (
    'csv',
    'CSV таблица',
    '/csv/river-house.csv',
    true,
    '{"object_kind":"flat","statuses":{"free":"include","booked":"include","sold":"exclude"},"require_media":true}'::jsonb
)
ON CONFLICT (code) DO NOTHING;
