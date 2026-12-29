-- Отдельный пустой фид ДомКлик «готовое жилье» (у подрядчика он без объектов).
INSERT INTO cian.feed_targets (code, title, url_path, enabled, settings)
VALUES (
    'domclick_ready',
    'Домклик (готовое жилье)',
    '/domclick-ready/river-house.xml',
    true,
    '{"object_kind":"flat","statuses":{"free":"exclude","booked":"exclude","sold":"exclude"},"empty":true}'::jsonb
)
ON CONFLICT (code) DO NOTHING;
