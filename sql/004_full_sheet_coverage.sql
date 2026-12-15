-- =====================================================================
-- 004: полное покрытие листа «Прайс с индикаторами»
-- Всё, что есть в таблице, должно быть в БД: базовые цены, акции, выгода,
-- отделка, вид из окна, подъезд, особенности, параметры дома.
-- =====================================================================
BEGIN;

ALTER TABLE cian.units ADD COLUMN IF NOT EXISTS entrance text;
ALTER TABLE cian.units ADD COLUMN IF NOT EXISTS position_on_floor text;
ALTER TABLE cian.units ADD COLUMN IF NOT EXISTS view_from_window text;
ALTER TABLE cian.units ADD COLUMN IF NOT EXISTS balcony_type text;
ALTER TABLE cian.units ADD COLUMN IF NOT EXISTS loggias_raw text;

ALTER TABLE cian.units ADD COLUMN IF NOT EXISTS base_price numeric(14,2);
ALTER TABLE cian.units ADD COLUMN IF NOT EXISTS base_price_per_sqm numeric(12,2);
ALTER TABLE cian.units ADD COLUMN IF NOT EXISTS promo_text text;
ALTER TABLE cian.units ADD COLUMN IF NOT EXISTS promo_percent numeric(5,2);
ALTER TABLE cian.units ADD COLUMN IF NOT EXISTS benefit_amount numeric(14,2);
ALTER TABLE cian.units ADD COLUMN IF NOT EXISTS mortgage_promo_text text;
ALTER TABLE cian.units ADD COLUMN IF NOT EXISTS mortgage_promo_percent numeric(5,2);
ALTER TABLE cian.units ADD COLUMN IF NOT EXISTS mortgage_allowed boolean;

ALTER TABLE cian.units ADD COLUMN IF NOT EXISTS finish_surcharge_pre numeric(14,2);
ALTER TABLE cian.units ADD COLUMN IF NOT EXISTS finish_surcharge_full numeric(14,2);
ALTER TABLE cian.units ADD COLUMN IF NOT EXISTS finish_price_per_sqm_pre numeric(12,2);
ALTER TABLE cian.units ADD COLUMN IF NOT EXISTS finish_price_per_sqm_full numeric(12,2);

ALTER TABLE cian.units ADD COLUMN IF NOT EXISTS sale_type_raw text;

ALTER TABLE cian.buildings ADD COLUMN IF NOT EXISTS building_state text;

COMMENT ON COLUMN cian.units.entrance IS 'Подъезд № из листа';
COMMENT ON COLUMN cian.units.position_on_floor IS 'Номер на площадке';
COMMENT ON COLUMN cian.units.view_from_window IS 'Вид из окна: Река-котельная / Двор-Юг / ...';
COMMENT ON COLUMN cian.units.base_price IS 'Стоимость (базовая, без акции) — колонка «Стоимость»';
COMMENT ON COLUMN cian.units.base_price_per_sqm IS 'Стоимость 1 кв.м. (базовая)';
COMMENT ON COLUMN cian.units.promo_percent IS 'Акция, % (числом); promo_text — как в листе («5%»)';
COMMENT ON COLUMN cian.units.benefit_amount IS 'Выгода, руб.';
COMMENT ON COLUMN cian.units.finish_surcharge_pre IS 'Надбавка за предчистовую отделку, руб.';
COMMENT ON COLUMN cian.units.finish_surcharge_full IS 'Надбавка за чистовую отделку, руб.';
COMMENT ON COLUMN cian.units.finish_price_per_sqm_pre IS 'Цена м² с предчистовой отделкой';
COMMENT ON COLUMN cian.units.finish_price_per_sqm_full IS 'Цена м² с чистовой отделкой';
COMMENT ON COLUMN cian.units.mortgage_allowed IS 'Признак «Ипотека» из листа';
COMMENT ON COLUMN cian.units.sale_type_raw IS 'Тип продажи как в листе (ДКП); sale_type — смапленное значение для Циан';
COMMENT ON COLUMN cian.buildings.building_state IS 'Стадия строительства дома как в листе («дом сдан»)';

COMMIT;
