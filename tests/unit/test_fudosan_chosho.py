"""不動産等の譲受けの対価・あっせん手数料の支払調書と合計表（payroll/fudosan.py）。

正解は国税庁「令和8年分 給与所得の源泉徴収票等の法定調書の作成と提出の手引」第6章・第7章・第8章・参考（35ページ）。
"""
import copy
import datetime
import json
import unittest
from pathlib import Path

from opentax import api
from opentax.etax.xtx import XtxError
from opentax.payroll.fudosan import brokerage_values, calculate, fee_values, purchase_values, total_values

CASE = Path(__file__).resolve().parents[1] / "cases" / "fudosan-chosho" / "input.json"
SCHEMA = Path(__file__).resolve().parents[2] / ".cache" / "etax" / "ksk2-2026-08" / "files" / "e-tax19"


def _data() -> dict:
    return json.loads(CASE.read_text(encoding="utf-8"))


class FudosanChoshoTest(unittest.TestCase):
    def test_limits(self):
        c = calculate(_data())
        self.assertEqual([(p["name"], p["submit"]) for p in c["purchases"]], [("国税　一郎", True), ("財務　花子", False)])   # 100万円超
        self.assertEqual([(b["name"], b["submit"]) for b in c["brokerage"]], [("仲介不動産株式会社", True), ("紹介　次郎", False)])  # 15万円超

    def test_exactly_limit_is_not_submitted(self):
        d = _data()
        d["purchases"][0]["items"][0]["amount"] = 1_000_000
        d["brokerage"][0]["rows"][0]["amount"] = 150_000
        c = calculate(d)
        self.assertFalse(c["purchases"][0]["submit"])
        self.assertFalse(next(b for b in c["brokerage"] if b["name"] == "仲介不動産株式会社")["submit"])

    def test_same_payee_is_summed(self):
        d = _data()
        d["purchases"][1]["items"].append({"type": "土地", "location": "東京都中央区銀座一丁目1番1号", "acquired_on": "2026-05-10", "amount": 200000})
        c = calculate(d)
        self.assertEqual(c["purchases"][1]["total"], 1_100_000)
        self.assertTrue(c["purchases"][1]["submit"])

    def test_purchase_tekiyo(self):
        c = calculate(_data())
        v = purchase_values(c["purchases"][0], 2026, False)
        self.assertEqual(v["FYF00000"], "売買　令和8年8月27日現金400,000円　令和8年9月28日振込4,400,000円")
        self.assertEqual(v["FYG00050"], 220000)          # あっせんをした者（手引 ⑩）
        self.assertEqual(v["FYE00050"], ["平方メートル"])

    def test_omitted_brokerage_in_total_tekiyo(self):
        c = calculate(_data())
        v = total_values(c, _data()["filer"])
        self.assertEqual((v["BLM00020"], v["BLM00030"], v["BLM00050"], v["BLM00060"]), (2, 5_700_000, 1, 4_800_000))
        self.assertEqual((v["BLN00020"], v["BLN00030"], v["BLN00050"], v["BLN00060"]), (2, 480_000, 1, 370_000))
        self.assertEqual(v["BLN00070"], "外1人220,000")

    def test_agent_of_unsubmitted_purchase_goes_to_brokerage(self):
        d = _data()
        d["purchases"][0]["items"][0]["amount"] = 900_000
        c = calculate(d)
        self.assertEqual(c["omitted"], [])
        self.assertIn("株式会社税務不動産", [b["name"] for b in c["brokerage"]])

    def test_exclude_tax(self):
        d = _data()
        d["exclude_tax"] = True
        d["purchases"] = []
        c = calculate(d)
        v = brokerage_values(c["brokerage"][0], c["brokerage"][0]["slips"][0], True)
        self.assertEqual(v["EAE00030"], [370000 - 33636])
        self.assertEqual(v["EAG00000"], "消費税等33,636円")   # 手引 35ページ

    def test_exclude_tax_land_without_tax(self):
        d = _data()
        d["exclude_tax"] = True
        c = calculate(d)                                   # 土地（tax なし）は税込のまま
        v = purchase_values(c["purchases"][0], 2026, True)
        self.assertEqual(v["FYE00070"], [4_800_000])
        self.assertEqual(v["FYG00050"], 200_000)
        self.assertIn("あっせん手数料の消費税等20,000円", v["FYF00000"])   # 手引 35ページ

    def test_same_broker_omitted_and_separate_is_summed(self):
        d = _data()
        d["purchases"][0]["agent"]["amount"] = 100_000
        d["purchases"][0]["agent"]["tax"] = 0
        d["brokerage"].append({"payee": {"name": "株式会社税務不動産", "address": "東京都千代田区丸の内一丁目1番1号"},
                               "rows": [{"kubun": "譲渡", "date": "2026-10-01", "amount": 100_000}]})
        c = calculate(d)
        b = next(b for b in c["brokerage"] if b["name"] == "株式会社税務不動産")
        self.assertTrue(b["submit"])                       # 年中の合計20万円（手引 29ページ）
        self.assertEqual(b["total"], 100_000)

    def test_date_outside_year_stops(self):
        d = _data()
        d["brokerage"][0]["rows"][0]["date"] = "2025-12-30"
        with self.assertRaises(XtxError):
            calculate(d)
        d = _data()
        d["purchases"][0]["agent"]["fee_date"] = "2027-01-05"
        with self.assertRaises(XtxError):
            calculate(d)

    def test_manner_and_payments_required(self):
        for change in (lambda d: d["purchases"][0].pop("manner"),
                       lambda d: d["purchases"][0].pop("payments"),
                       lambda d: d["purchases"][0]["payments"][0].pop("amount"),
                       lambda d: d["purchases"][0].update(manner="交換", payments=[]),
                       lambda d: d["purchases"][0]["items"][0].update(location="支払総額")):
            d = _data()
            change(d)
            with self.assertRaises(XtxError):
                calculate(d)

    def test_name_spacing_is_same_person(self):
        d = _data()
        d["purchases"][1]["payee"]["name"] = "財務 花子"
        d["purchases"].append(copy.deepcopy(d["purchases"][1]))
        d["purchases"][2]["payee"]["name"] = "財務　花子"
        c = calculate(d)
        self.assertEqual(len(c["purchases"]), 2)
        self.assertTrue(c["purchases"][1]["submit"])       # 90万円＋90万円

    def test_individual_not_realtor_stops(self):
        d = _data()
        d["filer"]["kind"] = "個人"
        with self.assertRaises(XtxError):
            calculate(d)

    def test_bad_kubun_stops(self):
        d = _data()
        d["brokerage"][0]["rows"][0]["kubun"] = "仲介"
        with self.assertRaises(XtxError):
            calculate(d)

    def test_rents(self):
        c = calculate(_data())
        self.assertEqual([(o["name"], o["total"], o["submit"]) for o in c["rents"]],
                         [("国税　花子", 1_200_000, True), ("貸ビル株式会社", 200_000, True)])   # 法人への家賃は除く（手引 25ページ）
        v = total_values(c, _data()["filer"])
        self.assertEqual((v["BLL00020"], v["BLL00030"], v["BLL00050"], v["BLL00060"]), (2, 1_400_000, 2, 1_400_000))

    def test_fees(self):
        c = calculate(_data())
        self.assertEqual([f["submit"] for f in c["fees"]], [True, False, True])   # 5万円超（手引 23ページ (7)）
        v = total_values(c, _data()["filer"])
        self.assertEqual((v["BLK00100"], v["BLK00110"], v["BLK00120"], v["BLK00130"]), (2, 1, 588_830, 19_939))
        self.assertEqual((v["BLK00530"], v["BLK00550"], v["BLK00560"]), (2, 1, 588_830))
        self.assertEqual((v["BLK00600"], v["BLK00610"], v["BLK00620"], v["BLK00630"]), (1, 1, 561_330, 18_408))
        self.assertEqual([v.get(t) for t in ("BLG00010", "BLG00030", "BLG00040")], [None, "14", "14"])

    def test_fee_class_and_go(self):
        for change in (lambda d: d["fees"][0].update(go=9), lambda d: d["fees"][0].update(**{"class": "競馬の賞金"}),
                       lambda d: d["fees"][0].update(**{"class": "外交員等"}), lambda d: d["fees"][0]["payee"].pop("kind"),
                       lambda d: d["fees"][0].pop("category")):
            d = _data()
            change(d)
            with self.assertRaises(XtxError):
                calculate(d)
        d = _data()
        d["fees"][1].update(**{"class": "外交員等", "go": 4, "amount": 500_000})
        self.assertFalse(calculate(d)["fees"][1]["submit"])   # 外交員等は50万円超

    def test_corp_rent_agent_goes_to_brokerage(self):
        d = _data()
        d["rents"] = [{"payee": {"name": "貸ビル株式会社", "address": "東京都港区新橋一丁目1番1号", "kind": "法人"},
                       "rows": [{"kubun": "家賃", "amount": 6_000_000}],
                       "agent": {"name": "賃貸仲介株式会社", "address": "東京都港区新橋二丁目2番2号", "fee_date": "2026-04-01", "amount": 500_000}}]
        c = calculate(d)
        b = next(b for b in c["brokerage"] if b["name"] == "賃貸仲介株式会社")
        self.assertTrue(b["submit"])
        self.assertEqual(b["slips"][0]["rows"][0]["kubun"], "借受け")

    def test_corp_rent_kubun(self):
        d = _data()
        d["rents"][1]["rows"].append({"kubun": "船舶の使用料", "amount": 600_000})
        d["rents"][1]["rows"].append({"kubun": "礼金", "amount": 100_000})
        c = calculate(d)
        self.assertEqual([r["kubun"] for r in c["rents"][1]["rows"]], ["更新料", "礼金"])
        d["rents"][1]["rows"].append({"kubun": "看板設置料", "amount": 100_000})
        with self.assertRaises(XtxError):
            calculate(d)

    def test_fee_classes_judged_separately(self):
        d = _data()
        d["fees"] = [{"payee": {"name": "外交　太郎", "address": "東京都港区1-1", "kind": "個人"}, "class": "外交員等", "go": 4,
                      "category": "外交員報酬", "amount": 400_000, "withheld": 0, "tekiyo": "x"},
                     {"payee": {"name": "外交　太郎", "address": "東京都港区1-1", "kind": "個人"}, "go": 1,
                      "category": "講演料", "amount": 30_000, "withheld": 3063}]
        self.assertFalse(calculate(d)["fees"][0]["submit"])   # 区分ごとに判定（手引 23ページ）
        d["fees"][1]["amount"] = 60_000
        f = calculate(d)["fees"][0]
        self.assertTrue(f["submit"])
        self.assertEqual([r["category"] for r in f["sub_rows"]], ["講演料"])

    def test_fee_withheld_required(self):
        for change in (lambda d: d["fees"][0].pop("withheld"), lambda d: d["fees"][0].update(withheld=999_999),
                       lambda d: d["fees"][0].update(unpaid=-5), lambda d: d["fees"][0].update(go=3),
                       lambda d: d["fees"][0].update(go=6), lambda d: d["fees"][0].update(go=4)):
            d = _data()
            change(d)
            with self.assertRaises(XtxError):
                calculate(d)

    def test_fee_tekiyo_only_submitted_rows(self):
        d = _data()
        d["exclude_tax"] = True
        d["fees"] = [{"payee": {"name": "外交　太郎", "address": "東京都港区1-1", "kind": "個人"}, "class": "外交員等", "go": 4,
                      "category": "外交員報酬", "amount": 440_000, "tax": 40_000, "withheld": 0, "tekiyo": "外交員メモ"},
                     {"payee": {"name": "外交　太郎", "address": "東京都港区1-1", "kind": "個人"}, "go": 1,
                      "category": "講演料", "amount": 66_000, "tax": 6_000, "withheld": 6126}]
        v = fee_values(calculate(d)["fees"][0], True)
        self.assertEqual(v["ECF00000"], "消費税等6,000円")   # 調書に書く行の分だけ（手引 35ページ）

    @unittest.skipUnless((SCHEMA / "19XMLスキーマ" / "hoteishiryo").exists(), "公式XSD（法定資料）がない（opentax fetch-spec --set ksk2-2026-08）")
    def test_xtx_passes_xsd(self):
        c = api.fudosan_chosho_calculate(_data())
        xml = api.fudosan_chosho_export(c, SCHEMA, today=datetime.date(2026, 11, 22))
        self.assertEqual(api.validate_xtx(xml, SCHEMA, "PHS0051"), [])
        self.assertIn(b"HSZ592-1", xml)
        self.assertNotIn(b"HSZ592-2", xml)


if __name__ == "__main__":
    unittest.main()
