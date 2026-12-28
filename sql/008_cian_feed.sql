-- =====================================================================
-- 008: SaleType для Циан и параметры сборки фида
-- ДКП в сданном доме = свободная продажа (free).
-- =====================================================================
BEGIN;

INSERT INTO cian.sale_types (raw_value, cian_code, note)
VALUES ('ДКП', 'free', 'Договор купли-продажи в сданном доме = свободная продажа')
ON CONFLICT (raw_value) DO UPDATE
    SET cian_code = COALESCE(cian.sale_types.cian_code, EXCLUDED.cian_code),
        updated_at = now();

-- Для Циан не используем объекты без пригодных изображений: так в фид не попадут
-- новые квартиры, у которых ещё нет фото/планировки. Флаг можно поменять в settings.
UPDATE cian.feed_targets
SET settings = settings || '{"require_media": true}'::jsonb,
    updated_at = now()
WHERE code = 'cian'
  AND NOT (settings ? 'require_media');

COMMIT;
