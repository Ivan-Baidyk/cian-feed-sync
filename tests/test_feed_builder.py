import unittest
from decimal import Decimal
from xml.etree import ElementTree as ET

from app.feed_builder import (
    CATEGORY,
    FeedSkip,
    _split_phone,
    build_object,
    flat_rooms_count,
    sanitize_description,
    validate_feed_tree,
)
from app.media_store import image_rel_path, public_image_url
from app.platform_feeds import (
    CSV_COLUMNS,
    render_avito,
    render_csv,
    render_yandex,
)


def unit(**overrides):
    data = {
        "id": 1,
        "external_id": "11229822",
        "apartment_number": "59",
        "section": "1",
        "floor": 12,
        "rooms": 3,
        "is_studio": False,
        "is_penthouse": False,
        "is_free_layout": False,
        "is_euro_layout": False,
        "is_apartments": False,
        "area_total": Decimal("80.9"),
        "area_living": Decimal("36.9"),
        "area_kitchen": Decimal("18.6"),
        "wc_separate": None,
        "wc_combined": 2,
        "balconies": 0,
        "loggias": 0,
        "windows_view": "Во двор",
        "decoration": "none",
        "description": "Просторная семейная квартира в жилом комплексе RIVER HOUSE Щёлково.",
        "status": "free",
        "sale_type": None,
        "sale_type_raw": "ДКП",
        "sale_type_code": "free",
        "mortgage_allowed": True,
        "latitude": Decimal("55.922251"),
        "longitude": Decimal("37.994398"),
        "cian_jk_id": 6616,
        "jk_name": "RIVER HOUSE Щелково",
        "jk_developer": "",
        "jk_address": "Советская, 60",
        "building_name": "Советская, 60",
        "building_address": "Советская, 60",
        "cian_house_id": 48483,
        "floors_count": 20,
        "material_type": "monolith",
        "ceiling_height": Decimal("3.3"),
        "passenger_lifts": 2,
        "cargo_lifts": 2,
        "parking_type": "underground",
        "completion_quarter": 1,
        "completion_year": 2023,
        "is_complete": True,
        "building_latitude": Decimal("55.922251"),
        "building_longitude": Decimal("37.994398"),
        "building_sales_phone": "+74954632590",
    }
    data.update(overrides)
    return data


def settings(**overrides):
    data = {
        "sales_phone": "+74954632590",
        "address": "Московская область, Щелково, Советская, 60",
        "developer": "Застройщик «СЗ РИВЕРХАУС»",
        "statuses": {"free": "free", "booked": "booked", "sold": "exclude"},
        "currency": "RUB",
        "require_media": True,
        "allowed_video_hosts": ["vk.com", "vkvideo.ru", "rutube.ru"],
    }
    data.update(overrides)
    return data


def prices():
    return [{"is_base": True, "purchase_type_code": "cash", "price": Decimal("13636342")}]


def photos():
    return [
        {"id": 1, "url": "https://example.test/layout.jpg", "photo_type": "layout",
         "source": "profitbase", "sort_order": 0, "is_default": True},
        {"id": 2, "url": "https://example.test/photo.jpg", "photo_type": "building",
         "source": "profitbase", "sort_order": 1, "is_default": False},
    ]


class FeedBuilderTest(unittest.TestCase):
    def test_sanitize_description(self):
        raw = "  <b>Текст</b> & «дом» – №1 / 2\\3\n\n\n\nЕщё текст.  "
        text = sanitize_description(raw)
        self.assertTrue(text.startswith("Текст"))
        self.assertNotIn("&", text)
        self.assertNotIn("№", text)
        self.assertNotIn("/", text)
        self.assertNotIn("\\", text)
        self.assertIn('"дом"', text)
        self.assertIn("-", text)

    def test_description_limit(self):
        self.assertEqual(len(sanitize_description("x" * 4000)), 3000)

    def test_flat_rooms_count(self):
        self.assertEqual(flat_rooms_count({"rooms": 3, "is_studio": False, "is_free_layout": False}), 3)
        self.assertEqual(flat_rooms_count({"rooms": 0, "is_studio": True, "is_free_layout": False}), 9)
        self.assertEqual(flat_rooms_count({"rooms": 0, "is_studio": False, "is_free_layout": True}), 7)
        self.assertEqual(flat_rooms_count({"rooms": 7, "is_studio": False, "is_free_layout": False}), 6)
        self.assertIsNone(flat_rooms_count({"rooms": 0, "is_studio": False, "is_free_layout": False}))

    def test_phone(self):
        self.assertEqual(_split_phone("+7 (495) 463-25-90"), ("+7", "4954632590"))
        self.assertEqual(_split_phone("8 495 463 25 90"), ("+7", "4954632590"))
        self.assertIsNone(_split_phone(""))

    def test_build_object(self):
        obj = build_object(unit(), prices(), photos(), [], settings())
        self.assertEqual(obj.tag, "object")
        self.assertEqual(obj.findtext("Category"), CATEGORY)
        self.assertEqual(obj.findtext("ExternalId"), "11229822")
        self.assertEqual(obj.findtext("SaleType"), "free")
        self.assertEqual(obj.findtext("Phones/PhoneSchema/CountryCode"), "+7")
        self.assertEqual(obj.findtext("JKSchema/Id"), "6616")
        self.assertEqual(obj.findtext("JKSchema/House/Id"), "48483")
        self.assertEqual(obj.findtext("FlatRoomsCount"), "3")
        self.assertEqual(obj.findtext("LayoutPhoto/FullUrl"), "https://example.test/layout.jpg")
        self.assertEqual(obj.findtext("LayoutPhoto/IsDefault"), "1")
        self.assertEqual(obj.findtext("Photos/PhotoSchema/IsDefault"), "0")
        self.assertEqual(obj.findtext("SaleType"), "free")

        root = ET.Element("feed")
        ET.SubElement(root, "feed_version").text = "2"
        root.append(obj)
        validate_feed_tree(root)

    def test_no_media_skipped(self):
        with self.assertRaises(FeedSkip):
            build_object(unit(), prices(), [], [], settings(require_media=True))

    def test_no_media_allowed_when_disabled(self):
        obj = build_object(unit(), prices(), [], [], settings(require_media=False))
        self.assertEqual(obj.tag, "object")

    def test_sale_type_required(self):
        u = unit(sale_type_code=None, sale_type=None)
        with self.assertRaises(FeedSkip):
            build_object(u, prices(), photos(), [], settings())

    def test_public_image_url(self):
        self.assertEqual(
            public_image_url(
                "https://feed.river-house.ru/images",
                "https://aimentorcrm.com/rh-media/uploads/preset/14876/a.jpg",
            ),
            "https://feed.river-house.ru/images/aimentorcrm.com/rh-media/uploads/preset/14876/a.jpg",
        )
        self.assertEqual(
            public_image_url(
                "https://feed.river-house.ru/images",
                "https://river-house.ru/uploads/facing-slides/a.jpg",
            ),
            "https://feed.river-house.ru/images/river-house.ru/uploads/facing-slides/a.jpg",
        )
        self.assertEqual(image_rel_path("https://aimentorcrm.com/rh-media/uploads/a.jpg"),
                         "aimentorcrm.com/rh-media/uploads/a.jpg")
        self.assertIsNone(image_rel_path("../../etc/passwd"))

    def test_build_object_rewrites_images(self):
        obj = build_object(
            unit(), prices(), photos(), [], settings(),
            image_base_url="https://feed.river-house.ru/images",
        )
        self.assertEqual(
            obj.findtext("LayoutPhoto/FullUrl"),
            "https://feed.river-house.ru/images/example.test/layout.jpg",
        )
        self.assertEqual(
            obj.findtext("Photos/PhotoSchema/FullUrl"),
            "https://feed.river-house.ru/images/example.test/photo.jpg",
        )

    def test_render_yandex(self):
        target = settings(
            sales_agent={
                "category": "developer", "phone": "+74958448250", "url": "river-house.ru",
                "name": 'ООО "РИВЕРХАУС"', "organization": 'ООО "РИВЕРХАУС"',
                "email": "sale@river-house.ru", "photo": "",
            },
            deal_status="продажа от застройщика",
            property_type="жилая",
            building_name="River House",
            building_section="Советская, 60",
            building_state="hand-over",
            region="Московская область",
            locality_name="Щелково, Советская, 60",
            address="Советская, 60",
            allowed_video_hosts=["youtube.com", "youtu.be"],
            _platform_ids={"jk": "87440", "building": "915263"},
        )
        data, count, skipped = render_yandex(
            target, [unit()], {1: prices()}, {1: photos()}, {1: [{"url": "https://youtu.be/IKgtQDqCoV8"}]},
        )
        self.assertEqual(count, 1)
        self.assertEqual(skipped, [])
        ns = "{http://webmaster.yandex.ru/schemas/feed/realty/2010-06}"
        root = ET.fromstring(data)
        offer = root.find(ns + "offer")
        self.assertEqual(offer.get("internal-id"), "11229822")
        self.assertEqual(offer.findtext(ns + "category"), "квартира")
        self.assertIsNotNone(offer.find(ns + "balcony"))
        self.assertEqual(offer.findtext(ns + "video-review/" + ns + "youtube-video-review-url"), "https://youtu.be/IKgtQDqCoV8")

    def test_render_avito(self):
        target = settings(
            address="Щелково, Советская, 60, Московская область, Советская, 60",
            contact_phone="+74951722279",
            manager_name="Отдел продаж",
            contact_method="По телефону",
            property_rights="Застройщик",
            category="Квартиры",
            operation_type="Продам",
            status="Квартира",
            market_type="Новостройка",
            house_type="Монолитно-кирпичный",
            ad_status="Free",
            deal_type="ДКП",
            _platform_ids={"jk": "5268220"},
        )
        data, count, _ = render_avito(
            target, [unit(room_type="Изолированная")], {1: prices()}, {1: photos()}, {1: []},
        )
        self.assertEqual(count, 1)
        ad = ET.fromstring(data).find("Ad")
        self.assertEqual(ad.findtext("Id"), "11229822")
        self.assertEqual(ad.findtext("NewDevelopmentId"), "5268220")
        self.assertEqual(ad.findtext("RoomType/Option"), "Изолированная")
        self.assertEqual(ad.findtext("BathroomMulti/Option"), "Совмещенный")

    def test_render_csv(self):
        u = unit(source_csv={"ID помещения": "old", "Номер помещения": "1", "Описание": "Текст"})
        data, count, _ = render_csv(
            settings(require_media=True), [u], {1: prices()}, {1: photos()}, {1: []},
        )
        self.assertEqual(count, 1)
        import csv
        import io
        rows = list(csv.reader(io.StringIO(data.decode("utf-8-sig"))))
        self.assertEqual(rows[0], CSV_COLUMNS)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1][0], "11229822")
        self.assertEqual(rows[1][2], "13636342")
        self.assertTrue(rows[1][3].startswith("Просторная семейная квартира"))
        self.assertEqual(len(rows[1]), 103)

    def test_photos_limit(self):
        many = photos() + [
            {"id": i, "url": f"https://example.test/p{i}.jpg", "photo_type": "building",
             "source": "profitbase", "sort_order": i, "is_default": False}
            for i in range(3, 60)
        ]
        obj = build_object(unit(), prices(), many, [], settings())
        self.assertEqual(len(obj.findall("Photos/PhotoSchema")) + len(obj.findall("LayoutPhoto")), 50)

    def test_duplicate_external_id(self):
        obj = build_object(unit(), prices(), photos(), [], settings())
        root = ET.Element("feed")
        ET.SubElement(root, "feed_version").text = "2"
        root.append(obj)
        root.append(build_object(unit(), prices(), photos(), [], settings()))
        with self.assertRaises(Exception):
            validate_feed_tree(root)


if __name__ == "__main__":
    unittest.main()
