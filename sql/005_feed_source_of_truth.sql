-- =====================================================================
-- 005: схема cian как единый эталонный источник для всех фидов
-- Добавляет:
--   * зеркало данных Profitbase (rh_cian.flats / import_status)
--   * координаты объектов и домов
--   * расширенные медиа (фото, планировки, подписи, источник)
--   * тип цены (за объект / за м²)
--   * реестр площадок feed_targets и их идентификаторы feed_target_ids
--   * привязку feed_exports к площадке
-- =====================================================================
BEGIN;

-- ---------------------------------------------------------------------
-- 1. Зеркало Profitbase
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cian.profitbase_import_state (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source      text NOT NULL UNIQUE,
    imported_at timestamptz,
    generation  text,
    loaded_at   timestamptz NOT NULL DEFAULT now()
);
COMMENT ON TABLE cian.profitbase_import_state IS 'Состояние импорта Profitbase (rh_cian.import_status)';

CREATE TABLE IF NOT EXISTS cian.profitbase_flats (
    property_id     integer PRIMARY KEY,
    house_id        integer,
    number          text,
    section_name    text,
    section_number  bigint,
    floor           integer,
    rooms_amount    integer,
    studio          boolean,
    area_total      double precision,
    facing          text,
    site_cash_price double precision,
    loaded_at       timestamptz NOT NULL DEFAULT now()
);
COMMENT ON TABLE cian.profitbase_flats IS 'Зеркало rh_cian.flats (свободные квартиры из Profitbase)';

-- ---------------------------------------------------------------------
-- 2. Поля Profitbase в units, тип объекта
-- ---------------------------------------------------------------------
ALTER TABLE cian.units ADD COLUMN IF NOT EXISTS profitbase_property_id integer;
ALTER TABLE cian.units ADD COLUMN IF NOT EXISTS profitbase_house_id integer;
ALTER TABLE cian.units ADD COLUMN IF NOT EXISTS site_cash_price numeric(14,2);
ALTER TABLE cian.units ADD COLUMN IF NOT EXISTS object_kind text;

UPDATE cian.units SET object_kind = 'flat' WHERE object_kind IS NULL;
ALTER TABLE cian.units ALTER COLUMN object_kind SET DEFAULT 'flat';
ALTER TABLE cian.units ALTER COLUMN object_kind SET NOT NULL;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'units_object_kind_check') THEN
        ALTER TABLE cian.units ADD CONSTRAINT units_object_kind_check
            CHECK (object_kind IN ('flat', 'commercial', 'parking', 'storeroom'));
    END IF;
END $$;

CREATE UNIQUE INDEX IF NOT EXISTS units_profitbase_property_id_uq
    ON cian.units (profitbase_property_id) WHERE profitbase_property_id IS NOT NULL;

COMMENT ON COLUMN cian.units.profitbase_property_id IS 'ID объекта в Profitbase (property_id)';
COMMENT ON COLUMN cian.units.profitbase_house_id IS 'ID дома в Profitbase (house_id)';
COMMENT ON COLUMN cian.units.site_cash_price IS 'Цена 100% оплаты из Profitbase (site_cash_price)';
COMMENT ON COLUMN cian.units.object_kind IS 'Тип объекта: flat / commercial / parking / storeroom';

-- ---------------------------------------------------------------------
-- 3. Координаты домов (у квартир уже есть latitude/longitude)
-- ---------------------------------------------------------------------
ALTER TABLE cian.buildings ADD COLUMN IF NOT EXISTS latitude numeric(9,6);
ALTER TABLE cian.buildings ADD COLUMN IF NOT EXISTS longitude numeric(9,6);

-- ---------------------------------------------------------------------
-- 4. Медиа: источник, подписи, порядок в галерее
-- ---------------------------------------------------------------------
ALTER TABLE cian.unit_photos ADD COLUMN IF NOT EXISTS source text NOT NULL DEFAULT 'manual';
ALTER TABLE cian.unit_photos ADD COLUMN IF NOT EXISTS alt text;
ALTER TABLE cian.unit_photos ADD COLUMN IF NOT EXISTS title text;
ALTER TABLE cian.unit_photos ADD COLUMN IF NOT EXISTS order_in_gallery text;
COMMENT ON COLUMN cian.unit_photos.source IS 'Источник: sheet / profitbase / site / manual';
COMMENT ON COLUMN cian.unit_photos.photo_type IS 'realtyObject — фото, layout — планировка, building — дом/ЖК';

-- ---------------------------------------------------------------------
-- 5. Тип цены
-- ---------------------------------------------------------------------
ALTER TABLE cian.unit_prices ADD COLUMN IF NOT EXISTS price_type text NOT NULL DEFAULT 'total';
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'unit_prices_price_type_check') THEN
        ALTER TABLE cian.unit_prices ADD CONSTRAINT unit_prices_price_type_check
            CHECK (price_type IN ('total', 'per_sqm'));
    END IF;
END $$;
COMMENT ON COLUMN cian.unit_prices.price_type IS 'total — цена за объект, per_sqm — цена за м²';

-- ---------------------------------------------------------------------
-- 6. Реестр площадок и идентификаторы площадок
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cian.feed_targets (
    code       text PRIMARY KEY,
    title      text NOT NULL,
    url_path   text,
    enabled    boolean NOT NULL DEFAULT true,
    settings   jsonb NOT NULL DEFAULT '{}'::jsonb,
    validator  text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
COMMENT ON TABLE cian.feed_targets IS 'Площадки/фиды: cian, yandex, avito, domclick, domrf…';
COMMENT ON COLUMN cian.feed_targets.settings IS 'Константы площадки: телефоны, менеджер, правила статусов, ID и т.п.';

INSERT INTO cian.feed_targets (code, title, url_path, enabled, settings) VALUES
    ('cian',            'Циан',                        '/cian/feed.xml',            true,  '{"statuses":{"free":"free","booked":"booked","sold":"exclude"}}'),
    ('yandex',          'Яндекс Недвижимость',         '/yandex/feed.xml',          true,  '{"statuses":{"free":"include","booked":"include","sold":"exclude"}}'),
    ('nmarket',         'NMarket (формат Яндекса)',    '/yandex/feed.xml',          true,  '{"uses":"yandex","statuses":{"free":"include","sold":"exclude"}}'),
    ('avito',           'Авито (квартиры)',            '/avito/feed.xml',           true,  '{"statuses":{"free":"include","booked":"include","sold":"exclude"}}'),
    ('avito_commercial','Авито (коммерция)',           '/avito-commercial/feed.xml', true, '{"statuses":{"free":"include","sold":"exclude"}}'),
    ('domclick',        'Домклик',                     '/domclick/feed.xml',        true,  '{"statuses":{"free":"include","booked":"include","sold":"exclude"}}'),
    ('domrf',           'ДОМ.РФ',                      '/domrf/feed.xml',           true,  '{"statuses":{"free":"include","sold":"exclude"}}'),
    ('trendagent',      'TrendAgent',                  '/trendagent/feed.xml',      false, '{}')
ON CONFLICT (code) DO NOTHING;

CREATE TABLE IF NOT EXISTS cian.feed_target_ids (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    target_code text NOT NULL REFERENCES cian.feed_targets(code) ON DELETE CASCADE,
    entity_type text NOT NULL CHECK (entity_type IN ('jk', 'building', 'unit')),
    entity_id   bigint NOT NULL,
    platform_id text NOT NULL,
    url         text,
    created_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (target_code, entity_type, entity_id)
);
COMMENT ON TABLE cian.feed_target_ids IS 'ID сущностей во внешних площадках (ЖК, дом, объект)';
CREATE INDEX IF NOT EXISTS feed_target_ids_lookup_idx
    ON cian.feed_target_ids (entity_type, entity_id);

-- ---------------------------------------------------------------------
-- 7. feed_exports: площадка и ошибка
-- ---------------------------------------------------------------------
ALTER TABLE cian.feed_exports ADD COLUMN IF NOT EXISTS target_code text NOT NULL DEFAULT 'cian';
ALTER TABLE cian.feed_exports ADD COLUMN IF NOT EXISTS error text;
CREATE INDEX IF NOT EXISTS feed_exports_target_idx ON cian.feed_exports (target_code, generated_at DESC);

COMMIT;
