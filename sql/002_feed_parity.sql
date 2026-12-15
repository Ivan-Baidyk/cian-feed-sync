-- =====================================================================
-- 002: паритет с текущим Profitbase-фидом
-- Добавляет поля, которые есть в живом фиде, но отсутствуют в схеме.
-- Применять после 001_schema.sql. Идемпотентно.
-- =====================================================================
BEGIN;

-- Тип продажи (BargainTerms/SaleType). В листе — «Тип продажи: ДКП».
-- Допустимые значения Циан: dupt, dzhsk, free, fz214, investment, pdkp.
ALTER TABLE cian.units ADD COLUMN IF NOT EXISTS sale_type text
    CHECK (sale_type IN ('dupt','dzhsk','free','fz214','investment','pdkp'));

COMMENT ON COLUMN cian.units.sale_type IS 'BargainTerms/SaleType; обязателен в XSD Циан. ДКП нужно маппить (например, free или dupt — уточнить у Циан)';

-- Координаты (необязательны, но полезны для карты)
ALTER TABLE cian.units ADD COLUMN IF NOT EXISTS latitude numeric(9,6)
    CHECK (latitude BETWEEN -90 AND 90);
ALTER TABLE cian.units ADD COLUMN IF NOT EXISTS longitude numeric(9,6)
    CHECK (longitude BETWEEN -180 AND 180);

-- Контакты дома: телефон отдела продаж (в фиде Phones)
ALTER TABLE cian.buildings ADD COLUMN IF NOT EXISTS sales_phone text;
ALTER TABLE cian.buildings ADD COLUMN IF NOT EXISTS sales_email text;
COMMENT ON COLUMN cian.buildings.sales_phone IS 'Телефон в теге Phones; в текущем фиде один на все объекты';

-- Видео (Videos/VideoSchema), только VK/RUTUBE
CREATE TABLE IF NOT EXISTS cian.unit_videos (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    unit_id    bigint NOT NULL REFERENCES cian.units(id) ON DELETE CASCADE,
    url        text NOT NULL CHECK (url ~ '^https?://'),
    title      text,
    sort_order smallint NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (unit_id, url)
);
COMMENT ON TABLE cian.unit_videos IS 'Видео объекта (VK/RUTUBE). В текущем фиде — 61 ролик';

-- Связь с текущим Profitbase-фидом: сохраняем ExternalId, чтобы не создать дубли в Циан
ALTER TABLE cian.units ADD COLUMN IF NOT EXISTS legacy_external_id text;
CREATE UNIQUE INDEX IF NOT EXISTS units_legacy_external_id_uq
    ON cian.units (legacy_external_id) WHERE legacy_external_id IS NOT NULL;
COMMENT ON COLUMN cian.units.legacy_external_id IS 'Внешний ID из прежнего фида (например, Profitbase). При миграции переносится в external_id';

-- Признак источника цены: лист / прайс / ручная правка
ALTER TABLE cian.unit_prices ADD COLUMN IF NOT EXISTS source text NOT NULL DEFAULT 'sheet';
COMMENT ON COLUMN cian.unit_prices.source IS 'Откуда пришла цена: sheet, price_list, manual';

COMMIT;
