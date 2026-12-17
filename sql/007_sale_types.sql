-- =====================================================================
-- 007: SaleType (словарь сырых значений) + зеркало медиа
-- Пока просто сохраняем сырые значения типа продажи (например, «ДКП»),
-- маппинг в допустимые коды Циан заполняется позже в cian.sale_types.
-- =====================================================================
BEGIN;

CREATE TABLE IF NOT EXISTS cian.sale_types (
    raw_value  text PRIMARY KEY,
    cian_code  text CHECK (cian_code IN ('dupt', 'dzhsk', 'free', 'fz214', 'investment', 'pdkp')),
    note       text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
COMMENT ON TABLE cian.sale_types IS 'Справочник типов продажи: сырое значение из источника → код SaleType Циан (пока NULL)';

INSERT INTO cian.sale_types (raw_value)
SELECT DISTINCT sale_type_raw FROM cian.units WHERE sale_type_raw IS NOT NULL AND sale_type_raw <> ''
ON CONFLICT (raw_value) DO NOTHING;

CREATE OR REPLACE VIEW cian.v_unit_sale_types AS
SELECT u.id AS unit_id, u.external_id, u.apartment_number, u.sale_type_raw,
       u.sale_type, st.cian_code AS mapped_cian_sale_type
FROM cian.units u
LEFT JOIN cian.sale_types st ON st.raw_value = u.sale_type_raw;

COMMIT;
