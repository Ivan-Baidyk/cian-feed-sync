-- =====================================================================
-- 003: данные из листа важнее жёстких ограничений
-- В листе есть объекты, где жилая + кухня > общей площади, и описания
-- длиннее 3000 символов. БД хранит источник как есть; проверки и обрезку
-- под требования Циан делает сборщик фида.
-- =====================================================================
BEGIN;

ALTER TABLE cian.units DROP CONSTRAINT IF EXISTS units_area_consistency;
ALTER TABLE cian.units ADD CONSTRAINT units_area_positive
    CHECK (area_total > 0);

ALTER TABLE cian.units DROP CONSTRAINT IF EXISTS units_description_len;
ALTER TABLE cian.units ADD CONSTRAINT units_description_min_len
    CHECK (description IS NULL OR char_length(description) >= 15);

COMMENT ON CONSTRAINT units_description_min_len ON cian.units IS
    'Минимум 15 символов. Верхний лимит 3000 проверяется при сборке XML: в листе есть описания до 3244 символов';

COMMIT;
