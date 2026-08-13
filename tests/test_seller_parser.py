import unittest

from avito_parsers.seller import (
    _extract_detail,
    _find_all_items_url,
    _item_id_from_url,
    _seller_profile,
    _split_urls,
    _validated_listing_rows,
    _with_page,
)


class AvitoSellerParserTests(unittest.TestCase):
    def test_profile_and_show_all_link_are_extracted(self):
        source = "https://www.avito.ru/brands/i180102897/all?sellerId=seller-123"
        html = """
        <html><head><meta property="og:title" content="Запчасти Плюс — магазин на Авито"></head>
        <body>
          <script>{"sellerName":"Запчасти Плюс","rating":4.9,"reviewsCount":317,"itemsCount":74}</script>
          <a href="/brands/i180102897/items/all/zapchasti_i_aksessuary?s=profile_search_show_all&amp;sellerId=seller-123">Показать все</a>
        </body></html>
        """
        profile = _seller_profile(html, source)
        self.assertEqual(profile["seller_id"], "seller-123")
        self.assertEqual(profile["seller_name"], "Запчасти Плюс")
        self.assertEqual(profile["seller_rating"], 4.9)
        self.assertEqual(profile["seller_reviews"], 317)
        self.assertEqual(profile["seller_items_count"], 74)
        items_url = _find_all_items_url(html, source)
        self.assertIn("/items/all/", items_url)
        self.assertIn("sellerId=seller-123", items_url)

    def test_only_visible_cards_with_matching_url_ids_are_accepted(self):
        html = """
        <div data-marker="item" data-item-id="8174444476">
          <a data-marker="item-title" title="Насос Toyota" href="/moskva/zapchasti_i_aksessuary/nasos_toyota_8174444476">Насос Toyota</a>
          <meta itemProp="price" content="12500">
        </div>
        <div data-marker="item" data-item-id="9999999999">
          <a data-marker="item-title" title="Рассрочка" href="/moskva/zapchasti_i_aksessuary/nasos_toyota_8174444476">Рассрочка</a>
        </div>
        <script>{"id":"8888888888","title":"Премьер-Трейд+","urlPath":"/service/widget_7777777777"}</script>
        """
        rows, rejected = _validated_listing_rows(html, "https://www.avito.ru/brands/example/items", 1)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["avito_id"], "8174444476")
        self.assertEqual(rows[0]["title"], "Насос Toyota")
        self.assertEqual(rejected, 1)
        self.assertEqual(_item_id_from_url(rows[0]["url"]), "8174444476")

    def test_profile_card_shells_use_url_driven_embedded_json(self):
        html = """
        <div data-item-id="8078416900"></div>
        <script>{
          "id":"service-widget-123",
          "title":"Топливный насос Hyundai Kia 0445011509",
          "price":{"value":32500},
          "urlPath":"/moskva/zapchasti_i_aksessuary/toplivnyy_nasos_hyundai_kia_8078416900?context=test"
        }</script>
        <script>{"id":"9999999999","title":"Рассрочка","urlPath":"/service/widget_9999999999"}</script>
        """
        rows, rejected = _validated_listing_rows(html, "https://www.avito.ru/brands/example/items", 2)
        self.assertEqual(rejected, 0)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["avito_id"], "8078416900")
        self.assertEqual(rows[0]["title"], "Топливный насос Hyundai Kia 0445011509")
        self.assertEqual(rows[0]["price"], 32500)

    def test_detail_fields_are_extracted(self):
        row = {"title": "Старое название", "price": 1000, "avito_id": "8174444476"}
        html = """
        <html><head>
          <meta property="og:title" content="Насос Toyota 12345-ABC">
          <meta property="og:image" content="https://img.example/item.jpg">
          <meta name="description" content="Новый насос в наличии">
        </head><body>
          <script>{"price":12500,"totalViews":4321,"availableQuantity":7,"vendorCode":"12345-ABC","brandName":"Toyota","conditionName":"Новое","locationName":"Москва"}</script>
        </body></html>
        """
        result = _extract_detail(html, row)
        self.assertEqual(result["title"], "Насос Toyota 12345-ABC")
        self.assertEqual(result["price"], 12500)
        self.assertEqual(result["views"], 4321)
        self.assertEqual(result["quantity"], 7)
        self.assertEqual(result["article"], "12345-ABC")
        self.assertEqual(result["brand"], "Toyota")
        self.assertEqual(result["condition"], "Новое")
        self.assertEqual(result["location"], "Москва")

    def test_real_avito_itemprop_price_and_part_number_are_extracted(self):
        row = {"title": "Топливный насос", "price": "", "avito_id": "8078416900"}
        html = """
        <span content="32000" itemProp="price" data-marker="item-view/item-price">32 000 ₽</span>
        <ul><li><p><span>Номер запчасти<span>: </span></span><a>0445011509</a></p></li></ul>
        <script>{\"nomer_detali_oem\":\"0445011509\",\"itemPrice\":32000}</script>
        """
        result = _extract_detail(html, row)
        self.assertEqual(result["price"], 32000)
        self.assertEqual(result["article"], "0445011509")

    def test_urls_are_validated_and_paginated(self):
        urls = _split_urls("https://avito.ru/brands/test/all?sellerId=abc\nhttps://www.avito.ru/brands/second/all?sellerId=def")
        self.assertEqual(len(urls), 2)
        self.assertTrue(all(url.startswith("https://www.avito.ru/") for url in urls))
        page_url = _with_page(urls[0] + "&p=8", 2)
        self.assertIn("p=2", page_url)
        self.assertNotIn("p=8", page_url)
        with self.assertRaises(ValueError):
            _split_urls("https://example.com/seller")


if __name__ == "__main__":
    unittest.main()
