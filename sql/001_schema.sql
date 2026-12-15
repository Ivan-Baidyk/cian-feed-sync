-- =====================================================================
-- Cian feed schema (newBuildingFlatSale)
-- Database: vector_db   Schema: cian
-- Idempotent: safe to re-run (IF NOT EXISTS / OR REPLACE)
-- =====================================================================
BEGIN;

CREATE SCHEMA IF NOT EXISTS cian;
COMMENT ON SCHEMA cian IS 'Источник правды для XML-фида Циан: ЖК, дома, помещения, цены, синк Google Sheets, аудит';

CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- ---------------------------------------------------------------------
-- 1. Справочники
-- ---------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS cian.jk (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    cian_jk_id      integer UNIQUE,
    name            text NOT NULL,
    city            text,
    address         text,
    developer       text,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now()
);
COMMENT ON TABLE cian.jk IS 'Жилые комплексы (ЖК). cian_jk_id — ID ЖК в базе Циан';
COMMENT ON COLUMN cian.jk.cian_jk_id IS 'ID ЖК в Циан; NULL пока не получен от менеджера';

CREATE TABLE IF NOT EXISTS cian.buildings (
    id                  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    jk_id               bigint NOT NULL REFERENCES cian.jk(id) ON DELETE RESTRICT,
    cian_house_id       integer UNIQUE,
    name                text NOT NULL,
    address             text,
    floors_count        smallint CHECK (floors_count BETWEEN 1 AND 100),
    material_type       text CHECK (material_type IN ('brick','monolith','panel','block','wood','other')),
    ceiling_height      numeric(4,2) CHECK (ceiling_height > 0),
    passenger_lifts     smallint CHECK (passenger_lifts BETWEEN 0 AND 20),
    cargo_lifts         smallint CHECK (cargo_lifts BETWEEN 0 AND 20),
    parking_type        text CHECK (parking_type IN ('ground','multilevel','open','roof','underground')),
    completion_quarter  smallint CHECK (completion_quarter BETWEEN 1 AND 4),
    completion_year     smallint CHECK (completion_year BETWEEN 1990 AND 2100),
    is_complete         boolean NOT NULL DEFAULT false,
    created_at          timestamptz NOT NULL DEFAULT now(),
    updated_at          timestamptz NOT NULL DEFAULT now(),
    UNIQUE (jk_id, name)
);
COMMENT ON TABLE cian.buildings IS 'Дома/корпуса ЖК. cian_house_id — ID дома в Циан';

CREATE TABLE IF NOT EXISTS cian.purchase_types (
    code                    text PRIMARY KEY,
    title                   text NOT NULL,
    cian_purchase_type      text CHECK (cian_purchase_type IN ('mortgage','bankMortgage','installment')),
    requires_purchase_method boolean NOT NULL DEFAULT false,
    is_base                 boolean NOT NULL DEFAULT false,
    sort_order              smallint NOT NULL DEFAULT 100
);
COMMENT ON TABLE cian.purchase_types IS 'Способы оплаты: cash -> BargainTerms/Price, остальные -> AdditionalPrices/Option';
COMMENT ON COLUMN cian.purchase_types.cian_purchase_type IS 'Значение тега PurchaseType в Циан; NULL для 100% оплаты (базовая цена)';
COMMENT ON COLUMN cian.purchase_types.requires_purchase_method IS 'Нужен ли PurchaseMethodId (true для mortgage/installment, false для bankMortgage)';

INSERT INTO cian.purchase_types (code, title, cian_purchase_type, requires_purchase_method, is_base, sort_order) VALUES
    ('cash',               '100% оплата',            NULL,            false, true,  10),
    ('mortgage_developer', 'Ипотека от застройщика', 'mortgage',      true,  false, 20),
    ('mortgage_bank',      'Ипотека от банка',       'bankMortgage',  false, false, 30),
    ('installment',        'Рассрочка',              'installment',   true,  false, 40)
ON CONFLICT (code) DO NOTHING;

CREATE TABLE IF NOT EXISTS cian.promotions (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    cian_action_id  bigint NOT NULL UNIQUE,
    title           text,
    valid_from      date,
    valid_to        date,
    is_active       boolean NOT NULL DEFAULT true,
    created_at      timestamptz NOT NULL DEFAULT now()
);
COMMENT ON TABLE cian.promotions IS 'Акции/скидки Циан (тег ActionIds). ID заводятся в кабинете Циан';

CREATE TABLE IF NOT EXISTS cian.features (
    code    text PRIMARY KEY,
    title   text NOT NULL
);
COMMENT ON TABLE cian.features IS 'Особенности квартир (коды из листа «Особенности квартир»)';

-- ---------------------------------------------------------------------
-- 2. Помещения
-- ---------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS cian.units (
    id                  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    external_id         text NOT NULL UNIQUE,
    building_id         bigint NOT NULL REFERENCES cian.buildings(id) ON DELETE RESTRICT,
    apartment_number    text NOT NULL,
    section             text,
    floor               smallint NOT NULL CHECK (floor BETWEEN -2 AND 200),
    rooms               smallint NOT NULL CHECK (rooms BETWEEN 0 AND 7),
    is_studio           boolean NOT NULL DEFAULT false,
    is_penthouse        boolean NOT NULL DEFAULT false,
    is_free_layout      boolean NOT NULL DEFAULT false,
    is_euro_layout      boolean NOT NULL DEFAULT false,
    is_apartments       boolean NOT NULL DEFAULT false,
    area_total          numeric(7,2) NOT NULL CHECK (area_total > 0),
    area_living         numeric(7,2) CHECK (area_living > 0),
    area_kitchen        numeric(7,2) CHECK (area_kitchen > 0),
    area_rooms_raw      text,
    area_balcony        numeric(7,2) CHECK (area_balcony >= 0),
    area_without_balcony numeric(7,2) CHECK (area_without_balcony > 0),
    decoration          text CHECK (decoration IN ('none','prefinish','finish','designer')),
    wc_separate         smallint NOT NULL DEFAULT 0 CHECK (wc_separate BETWEEN 0 AND 10),
    wc_combined         smallint NOT NULL DEFAULT 0 CHECK (wc_combined BETWEEN 0 AND 10),
    balconies           smallint NOT NULL DEFAULT 0 CHECK (balconies BETWEEN 0 AND 10),
    loggias             smallint NOT NULL DEFAULT 0 CHECK (loggias BETWEEN 0 AND 10),
    windows_view        text,
    is_corner           boolean NOT NULL DEFAULT false,
    has_guest_wc        boolean NOT NULL DEFAULT false,
    is_opposite_lift    boolean NOT NULL DEFAULT false,
    redevelopment       text,
    layout_type         text,
    status              text NOT NULL DEFAULT 'free'
                        CHECK (status IN ('free','booked','sold','second_phase','archive')),
    description         text,
    gift                text,
    cian_category       text NOT NULL DEFAULT 'newBuildingFlatSale',
    published_at        timestamptz,
    unpublished_at      timestamptz,
    created_at          timestamptz NOT NULL DEFAULT now(),
    updated_at          timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT units_area_consistency CHECK (
        area_living IS NULL OR area_kitchen IS NULL OR area_total >= area_living + area_kitchen
    ),
    CONSTRAINT units_description_len CHECK (
        description IS NULL OR char_length(description) BETWEEN 15 AND 3000
    ),
    UNIQUE (building_id, apartment_number)
);
COMMENT ON TABLE cian.units IS 'Помещения (квартиры). Одна строка = один Object в XML-фиде';
COMMENT ON COLUMN cian.units.external_id IS 'Стабильный ID для Циан (ExternalId) и для матчинга со строкой Google Sheet';
COMMENT ON COLUMN cian.units.rooms IS '1-5 комнат, 6 — многокомнатная, 7 — свободная планировка, 0 — студия';
COMMENT ON COLUMN cian.units.area_rooms_raw IS 'Площади комнат в формате Циан: 29,3-15,8 (минус — раздельные, плюс — смежные)';
COMMENT ON COLUMN cian.units.status IS 'free — в продаже, booked — бронь, sold — продана, second_phase — 2 очередь, archive';
COMMENT ON COLUMN cian.units.cian_category IS 'newBuildingFlatSale для новостроек, flatSale для готового жилья';

CREATE TABLE IF NOT EXISTS cian.unit_features (
    unit_id     bigint NOT NULL REFERENCES cian.units(id) ON DELETE CASCADE,
    feature_code text NOT NULL REFERENCES cian.features(code) ON DELETE RESTRICT,
    PRIMARY KEY (unit_id, feature_code)
);

CREATE TABLE IF NOT EXISTS cian.unit_photos (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    unit_id     bigint NOT NULL REFERENCES cian.units(id) ON DELETE CASCADE,
    url         text NOT NULL CHECK (url ~ '^https?://'),
    sort_order  smallint NOT NULL DEFAULT 0,
    is_default  boolean NOT NULL DEFAULT false,
    photo_type  text NOT NULL DEFAULT 'realtyObject'
                CHECK (photo_type IN ('realtyObject','layout','building')),
    created_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (unit_id, url)
);
COMMENT ON TABLE cian.unit_photos IS 'Фото и планировки. Максимум 50 фото на объект, первое (is_default) — главное';

-- ---------------------------------------------------------------------
-- 3. Цены
-- ---------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS cian.unit_prices (
    id                  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    unit_id             bigint NOT NULL REFERENCES cian.units(id) ON DELETE CASCADE,
    purchase_type_code  text NOT NULL REFERENCES cian.purchase_types(code) ON DELETE RESTRICT,
    price               numeric(14,2) NOT NULL CHECK (price > 0 AND price <= 222000000000),
    price_per_sqm       numeric(12,2) CHECK (price_per_sqm > 0),
    currency            char(3) NOT NULL DEFAULT 'RUB' CHECK (currency IN ('RUB','USD','EUR')),
    discount_percent    numeric(5,2) CHECK (discount_percent BETWEEN 0 AND 100),
    promo_label         text,
    purchase_method_id  text,
    action_ids          text,
    is_base             boolean NOT NULL DEFAULT false,
    updated_at          timestamptz NOT NULL DEFAULT now(),
    UNIQUE (unit_id, purchase_type_code)
);
COMMENT ON TABLE cian.unit_prices IS 'Текущие цены по способам оплаты: одна строка на (помещение, способ оплаты)';
COMMENT ON COLUMN cian.unit_prices.purchase_method_id IS 'PurchaseMethodId для Циан (ипотека от застройщика / рассрочка); игнорируется для bankMortgage';
COMMENT ON COLUMN cian.unit_prices.action_ids IS 'ActionIds — ID акций через запятую';
COMMENT ON COLUMN cian.unit_prices.is_base IS 'Признак базовой цены (BargainTerms/Price). Ровно одна на помещение';

CREATE UNIQUE INDEX IF NOT EXISTS unit_prices_one_base
    ON cian.unit_prices (unit_id) WHERE is_base;

CREATE TABLE IF NOT EXISTS cian.unit_price_history (
    id                  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    unit_id             bigint NOT NULL REFERENCES cian.units(id) ON DELETE CASCADE,
    purchase_type_code  text NOT NULL,
    price               numeric(14,2) NOT NULL,
    price_per_sqm       numeric(12,2),
    changed_at          timestamptz NOT NULL DEFAULT now(),
    changed_by          text NOT NULL DEFAULT current_user,
    source              text NOT NULL DEFAULT 'sync'
);
COMMENT ON TABLE cian.unit_price_history IS 'История изменений цен (пишется триггером)';

-- ---------------------------------------------------------------------
-- 4. Синхронизация Google Sheets
-- ---------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS cian.sync_state (
    source              text PRIMARY KEY,
    spreadsheet_id      text NOT NULL,
    sheet_name          text NOT NULL,
    last_modified_time  timestamptz,
    last_content_hash   text,
    last_run_at         timestamptz,
    last_ok_at          timestamptz,
    is_enabled          boolean NOT NULL DEFAULT true
);
COMMENT ON TABLE cian.sync_state IS 'Состояние синка листа: последний modifiedTime/хэш, чтобы пропускать неизменённые прогоны';

CREATE TABLE IF NOT EXISTS cian.sync_runs (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source          text NOT NULL DEFAULT 'price_sheet',
    started_at      timestamptz NOT NULL DEFAULT now(),
    finished_at     timestamptz,
    status          text NOT NULL DEFAULT 'running'
                    CHECK (status IN ('running','ok','partial','failed')),
    rows_read       integer NOT NULL DEFAULT 0,
    rows_upserted   integer NOT NULL DEFAULT 0,
    rows_skipped    integer NOT NULL DEFAULT 0,
    rows_failed     integer NOT NULL DEFAULT 0,
    triggered_by    text NOT NULL DEFAULT 'cron',
    error           text
);
COMMENT ON TABLE cian.sync_runs IS 'Журнал прогонов синка. Одновременно допустим только один running (advisory lock в приложении)';

CREATE TABLE IF NOT EXISTS cian.sync_row_errors (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id          bigint NOT NULL REFERENCES cian.sync_runs(id) ON DELETE CASCADE,
    sheet_row       integer,
    external_id     text,
    column_name     text,
    raw_value       text,
    message         text NOT NULL,
    created_at      timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS cian.sheet_row_map (
    unit_id         bigint PRIMARY KEY REFERENCES cian.units(id) ON DELETE CASCADE,
    sheet_row       integer NOT NULL UNIQUE,
    row_hash        text NOT NULL,
    last_seen_run_id bigint REFERENCES cian.sync_runs(id) ON DELETE SET NULL,
    last_seen_at    timestamptz NOT NULL DEFAULT now()
);
COMMENT ON TABLE cian.sheet_row_map IS 'Сопоставление помещения и строки листа: нужно для точечных обновлений и поиска удалённых строк';

-- ---------------------------------------------------------------------
-- 5. Публикация фида
-- ---------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS cian.feed_exports (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    generated_at    timestamptz NOT NULL DEFAULT now(),
    objects_count   integer NOT NULL,
    bytes           bigint NOT NULL,
    sha256          text NOT NULL,
    file_path       text,
    xsd_valid       boolean,
    status          text NOT NULL DEFAULT 'ok' CHECK (status IN ('ok','failed'))
);
COMMENT ON TABLE cian.feed_exports IS 'Артефакты сборки XML-фида: что именно отдали Циан и когда';

-- ---------------------------------------------------------------------
-- 6. Аудит
-- ---------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS cian.change_log (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    table_name  text NOT NULL,
    row_pk      text NOT NULL,
    op          char(1) NOT NULL CHECK (op IN ('I','U','D')),
    old_data    jsonb,
    new_data    jsonb,
    changed_by  text NOT NULL DEFAULT current_user,
    changed_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS change_log_table_pk_idx ON cian.change_log (table_name, row_pk, changed_at DESC);

-- ---------------------------------------------------------------------
-- 7. Триггеры
-- ---------------------------------------------------------------------

CREATE OR REPLACE FUNCTION cian.tg_set_updated_at() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    NEW.updated_at = now();
    RETURN NEW;
END $$;

DROP TRIGGER IF EXISTS trg_jk_updated ON cian.jk;
CREATE TRIGGER trg_jk_updated BEFORE UPDATE ON cian.jk
    FOR EACH ROW EXECUTE FUNCTION cian.tg_set_updated_at();

DROP TRIGGER IF EXISTS trg_buildings_updated ON cian.buildings;
CREATE TRIGGER trg_buildings_updated BEFORE UPDATE ON cian.buildings
    FOR EACH ROW EXECUTE FUNCTION cian.tg_set_updated_at();

DROP TRIGGER IF EXISTS trg_units_updated ON cian.units;
CREATE TRIGGER trg_units_updated BEFORE UPDATE ON cian.units
    FOR EACH ROW EXECUTE FUNCTION cian.tg_set_updated_at();

DROP TRIGGER IF EXISTS trg_unit_prices_updated ON cian.unit_prices;
CREATE TRIGGER trg_unit_prices_updated BEFORE UPDATE ON cian.unit_prices
    FOR EACH ROW EXECUTE FUNCTION cian.tg_set_updated_at();

CREATE OR REPLACE FUNCTION cian.tg_price_history() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' OR NEW.price IS DISTINCT FROM OLD.price
       OR NEW.price_per_sqm IS DISTINCT FROM OLD.price_per_sqm THEN
        INSERT INTO cian.unit_price_history (unit_id, purchase_type_code, price, price_per_sqm)
        VALUES (NEW.unit_id, NEW.purchase_type_code, NEW.price, NEW.price_per_sqm);
    END IF;
    RETURN NEW;
END $$;

DROP TRIGGER IF EXISTS trg_unit_prices_history ON cian.unit_prices;
CREATE TRIGGER trg_unit_prices_history AFTER INSERT OR UPDATE ON cian.unit_prices
    FOR EACH ROW EXECUTE FUNCTION cian.tg_price_history();

CREATE OR REPLACE FUNCTION cian.tg_audit() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO cian.change_log (table_name, row_pk, op, old_data, new_data)
    VALUES (
        TG_TABLE_NAME,
        COALESCE((to_jsonb(NEW)->>'id'), (to_jsonb(OLD)->>'id')),
        left(TG_OP, 1),
        CASE WHEN TG_OP <> 'I' THEN to_jsonb(OLD) END,
        CASE WHEN TG_OP <> 'D' THEN to_jsonb(NEW) END
    );
    RETURN COALESCE(NEW, OLD);
END $$;

DROP TRIGGER IF EXISTS trg_units_audit ON cian.units;
CREATE TRIGGER trg_units_audit AFTER INSERT OR UPDATE OR DELETE ON cian.units
    FOR EACH ROW EXECUTE FUNCTION cian.tg_audit();

-- ---------------------------------------------------------------------
-- 8. Индексы
-- ---------------------------------------------------------------------

CREATE INDEX IF NOT EXISTS units_building_idx ON cian.units (building_id);
CREATE INDEX IF NOT EXISTS units_status_idx ON cian.units (status) WHERE status IN ('free','booked');
CREATE INDEX IF NOT EXISTS units_published_idx ON cian.units (published_at DESC) WHERE published_at IS NOT NULL;
CREATE INDEX IF NOT EXISTS units_description_trgm_idx ON cian.units USING gin (description gin_trgm_ops);
CREATE INDEX IF NOT EXISTS unit_prices_unit_idx ON cian.unit_prices (unit_id);
CREATE INDEX IF NOT EXISTS unit_prices_type_idx ON cian.unit_prices (purchase_type_code);
CREATE INDEX IF NOT EXISTS unit_photos_unit_idx ON cian.unit_photos (unit_id, sort_order);
CREATE INDEX IF NOT EXISTS sync_row_errors_run_idx ON cian.sync_row_errors (run_id);

-- ---------------------------------------------------------------------
-- 9. Представления
-- ---------------------------------------------------------------------

CREATE OR REPLACE VIEW cian.v_unit_prices AS
SELECT
    u.id AS unit_id,
    u.external_id,
    max(p.price)          FILTER (WHERE p.purchase_type_code = 'cash')               AS price_cash,
    max(p.price)          FILTER (WHERE p.purchase_type_code = 'mortgage_developer') AS price_mortgage,
    max(p.price)          FILTER (WHERE p.purchase_type_code = 'installment')        AS price_installment,
    max(p.price)          FILTER (WHERE p.purchase_type_code = 'mortgage_bank')      AS price_bank_mortgage,
    max(p.price_per_sqm)  FILTER (WHERE p.is_base)                                   AS price_per_sqm
FROM cian.units u
LEFT JOIN cian.unit_prices p ON p.unit_id = u.id
GROUP BY u.id, u.external_id;

COMMENT ON VIEW cian.v_unit_prices IS 'Цены, развёрнутые по колонкам: 100%, ипотека, рассрочка, ипотека банка';

CREATE OR REPLACE VIEW cian.v_publishable_units AS
SELECT u.*
FROM cian.units u
WHERE u.status IN ('free','booked')
  AND EXISTS (SELECT 1 FROM cian.unit_prices p WHERE p.unit_id = u.id AND p.is_base);

COMMENT ON VIEW cian.v_publishable_units IS 'Объекты, готовые к выгрузке: в продаже/бронь и с заполненной базовой ценой';

CREATE OR REPLACE VIEW cian.v_feed_units AS
SELECT
    u.external_id,
    u.cian_category,
    j.cian_jk_id,
    b.cian_house_id,
    u.apartment_number,
    u.section,
    u.floor,
    u.rooms,
    u.is_studio,
    u.is_penthouse,
    u.is_free_layout,
    u.area_total,
    u.area_living,
    u.area_kitchen,
    u.area_rooms_raw,
    u.decoration,
    u.wc_separate,
    u.wc_combined,
    u.balconies,
    u.loggias,
    u.windows_view,
    u.description,
    u.gift,
    jsonb_agg(
        jsonb_build_object(
            'purchase_type', p.purchase_type_code,
            'cian_type', pt.cian_purchase_type,
            'price', p.price,
            'price_per_sqm', p.price_per_sqm,
            'purchase_method_id', p.purchase_method_id,
            'action_ids', p.action_ids,
            'is_base', p.is_base
        ) ORDER BY pt.sort_order
    ) FILTER (WHERE p.id IS NOT NULL) AS prices
FROM cian.units u
JOIN cian.buildings b ON b.id = u.building_id
JOIN cian.jk j ON j.id = b.jk_id
LEFT JOIN cian.unit_prices p ON p.unit_id = u.id
LEFT JOIN cian.purchase_types pt ON pt.code = p.purchase_type_code
WHERE u.status IN ('free','booked')
GROUP BY u.id, u.external_id, j.cian_jk_id, b.cian_house_id;

COMMENT ON VIEW cian.v_feed_units IS 'Строки для сборщика XML: один объект = одна квартира со всеми ценами';

CREATE OR REPLACE VIEW cian.v_sync_health AS
SELECT
    s.source,
    s.last_run_at,
    s.last_ok_at,
    (SELECT count(*) FROM cian.sync_runs r WHERE r.source = s.source AND r.status = 'failed' AND r.started_at > now() - interval '1 day') AS failed_runs_24h,
    (SELECT count(*) FROM cian.units WHERE status IN ('free','booked')) AS publishable_units,
    (SELECT count(*) FROM cian.units) AS total_units,
    (SELECT count(*) FROM cian.units u2 WHERE status IN ('free','booked') AND NOT EXISTS (
        SELECT 1 FROM cian.unit_prices p WHERE p.unit_id = u2.id AND p.is_base)) AS units_without_price
FROM cian.sync_state s;

COMMENT ON VIEW cian.v_sync_health IS 'Оперативный healthcheck: свежесть синка, количество объектов, объекты без цены';

COMMIT;
