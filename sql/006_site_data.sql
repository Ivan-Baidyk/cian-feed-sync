-- =====================================================================
-- 006: данные сайта, которых не было в БД
--   * units.template_code, units.special_offers (акции/подарки)
--   * features.description, image, common_feature
--   * jk.site_name (название проекта на сайте)
--   * site_content — снимки контентных API сайта
-- =====================================================================
BEGIN;

ALTER TABLE cian.units ADD COLUMN IF NOT EXISTS template_code text;
ALTER TABLE cian.units ADD COLUMN IF NOT EXISTS special_offers jsonb NOT NULL DEFAULT '[]'::jsonb;

COMMENT ON COLUMN cian.units.template_code IS 'Код планировки/шаблона с сайта (templateCode)';
COMMENT ON COLUMN cian.units.special_offers IS 'Спецпредложения с сайта: ["Кладовая в подарок"], ["Машиноместо в подарок"] и т.п.';

ALTER TABLE cian.features ADD COLUMN IF NOT EXISTS description text;
ALTER TABLE cian.features ADD COLUMN IF NOT EXISTS image text;
ALTER TABLE cian.features ADD COLUMN IF NOT EXISTS common_feature boolean NOT NULL DEFAULT false;

COMMENT ON COLUMN cian.features.common_feature IS 'Общая особенность ЖК (лаунж-зона, охрана и т.п.), а не квартиры';

ALTER TABLE cian.jk ADD COLUMN IF NOT EXISTS site_name text;
COMMENT ON COLUMN cian.jk.site_name IS 'Название ЖК как на сайте (projectName)';

CREATE TABLE IF NOT EXISTS cian.site_content (
    key       text PRIMARY KEY,
    payload   jsonb NOT NULL,
    loaded_at timestamptz NOT NULL DEFAULT now()
);
COMMENT ON TABLE cian.site_content IS 'Снимки контентных API сайта: features, with-finishing, credit, contacts, promo-cards и т.д.';

COMMIT;
