"""OpenTax YELLOW のレシート・領収書の QR（opentax-receipt/1。DESIGN §36）。発行者・宛名はすべて架空。"""

import json
import unittest

from opentax import receipt as rc

REG = "T1234567890123"   # 架空の登録番号


class TestReceipt(unittest.TestCase):
    def test_make_and_parse(self):
        d = rc.make("架空商店", "R-001", "2026-11-22", [[8, 1080, 80], [10, 2200, 200]], kind="レシート", reg=REG,
                    items=[["2026-11-22", "パン", 1080, 8], ["2026-11-22", "洗剤", 2200, 10]])
        self.assertEqual(d["total"], 3280)
        text = rc.dumps(d)
        self.assertNotIn(" ", text)
        self.assertEqual(rc.parse(text), d)

    def test_items_omitted_when_too_long(self):
        items = [["2026-11-22", f"とても長い品名の商品その{i}", 1100, 10] for i in range(20)]
        d = rc.make("架空商店", "R-002", "2026-11-22", [[10, 22000, 2000]], reg=REG, items=items)
        self.assertEqual(d["items_omitted"], 1)
        self.assertLessEqual(len(rc.dumps(d).encode("utf-8")), rc.MAX_BYTES)

    def test_validate_errors(self):
        base = rc.make("架空商店", "R-003", "2026-11-22", [[10, 1100, 100]], reg=REG)
        for bad in ({"reg": "T123"}, {"date": "2026/11/22"}, {"total": 1000}, {"rates": [[5, 1100, 100]]},
                    {"rates": [[10, 1100, 100], [10, 0, 0]], "total": 1100}, {"v": "x"}, {"incl": 2}):
            with self.subTest(bad=bad):
                with self.assertRaises(rc.ReceiptError):
                    rc.validate({**base, **bad})
        with self.assertRaises(rc.ReceiptError):
            rc.parse("not json")

    def test_summarize(self):
        inv = rc.make("架空事務所", "GK1", "2026-11-20", [[10, 33000, 3000]], kind="請求書", reg=REG, to="架空商事")
        paid = rc.make("架空事務所", "GK1", "2026-11-22", [[10, 33000, 3000]], kind="領収書", reg=REG, ref="GK1")
        shop = rc.make("架空商店", "R-9", "2026-11-21", [[8, 1080, 80], [10, 550, 50]], kind="レシート", reg=REG)
        menzei = rc.make("架空の八百屋", "7", "2026-11-21", [[8, 540, 40]], kind="レシート")   # 登録番号なし
        s = rc.summarize([inv, paid, shop, shop, menzei])
        self.assertEqual(s["count"], 3)
        self.assertEqual(len(s["skipped"]), 2)   # 同じレシートの2回目・請求書の入金の領収書
        self.assertEqual(s["rates"][10]["invoice"], {"total": 33550, "tax": 3050})
        self.assertEqual(s["rates"][8]["invoice"], {"total": 1080, "tax": 80})
        self.assertEqual(s["rates"][8]["non_invoice"], {"total": 540, "tax": 40})

    def test_mixed_incl_stops(self):
        a = rc.make("架空商店", "1", "2026-11-22", [[10, 1100, 100]])
        b = rc.make("架空商店", "2", "2026-11-22", [[10, 1000, 100]], incl=0)
        with self.assertRaises(rc.ReceiptError):
            rc.summarize([a, b])

    def test_office_tool_payload_is_valid(self):
        """請求書ソフトが刷る形（領収書で ref・明細の日付が空・金額 null の行）も読める。"""
        d = json.loads('{"v":"opentax-receipt/1","kind":"領収書","iss":"架空事務所","reg":"T1234567890123","no":"GK5",'
                       '"date":"2026-11-22","to":"架空商事","ref":"GK5","total":13200,"incl":1,"rates":[[10,13200,1200]],'
                       '"items":[["2026-11-20","設立届",13200],["","国・県・市",null]],"items_omitted":1}')
        self.assertEqual(rc.validate(d)["no"], "GK5")


if __name__ == "__main__":
    unittest.main()
