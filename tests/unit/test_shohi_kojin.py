"""消費税の個人事業者（手続 RSH0010・RSH0030）と3割特例のテスト。

正解は国税庁「令和8年分 消費税及び地方消費税の確定申告の手引き 個人事業者用」（一般用・簡易課税用）の設例（国税商店）と
「２割特例用 確定申告の手引き（個人事業者・法人共通）」の設例（国税太郎）の数字。
"""

import datetime
import json
import unittest
from pathlib import Path

from opentax import api
from opentax.etax.xtx import XtxError
from opentax.shohi.calculate import ShohiInputError, ShohiOutOfScope, calculate
from opentax.shohi.etax import procedure

REPO = Path(__file__).resolve().parents[2]
CASES = REPO / "tests" / "cases"
SCHEMA = REPO / ".cache" / "etax" / "ksk2-2026-08" / "files" / "e-tax19"


def load(name: str) -> dict:
    return json.loads((CASES / name / "input.json").read_text(encoding="utf-8"))


def ippan() -> dict:
    return load("kokuzei-shoten-ippan-kojin")


def kani() -> dict:
    return load("kokuzei-shoten-kani-kojin")


def niwari() -> dict:
    return load("kokuzei-taro-niwari-kojin")


def sanwari() -> dict:
    """3割特例の見本（令和9年分。金額は架空）。"""
    raw = niwari()
    raw["method"] = "three_tenths"
    raw["period"] = {"start": "2027-01-01", "end": "2027-12-31"}
    raw["sales"] = {"reduced": 1_080_000, "standard": 6_600_000}
    del raw["sales_returns"]
    del raw["two_tenths_checks"]
    raw["three_tenths_checks"] = {k: False for k in ("not_from_exemption", "specified_period_over", "inheritance",
                                                     "adjustment_assets", "gold_bullion", "shortened_period", "foreign_no_pe")}
    return raw


def ab(v: dict) -> tuple[int, int]:
    return v["reduced"], v["standard"]


class GeneralExampleTest(unittest.TestCase):
    """一般用の設例（国税商店）。付表2-3 は 24ページ、付表1-3 は 28ページ、申告書は 32〜33ページ。"""

    def setUp(self):
        self.c = calculate(ippan())
        self.t1, self.t2, self.f1, self.f2 = self.c["fuhyo_1_3"], self.c["fuhyo_2_3"], self.c["form_1"], self.c["form_2"]

    def test_fuhyo_2_3(self):
        t2 = self.t2
        self.assertEqual((ab(t2["1"]), t2["4"], t2["6"], t2["7"]), ((12_138_888, 8_681_818), 20_820_706, 350_000, 21_170_706))
        self.assertEqual((ab(t2["9"]), ab(t2["10"])), ((8_736_000, 7_690_000), (504_746, 545_290)))
        # 経過措置: (1,375,100 × 7.8/110 × 80/100) ＋ (549,900 × 7.8/110 × 70/100) ＝ 105,300（20ページ）
        self.assertEqual((ab(t2["11"]), ab(t2["12"])), ((0, 1_925_000), (0, 105_300)))
        self.assertEqual(ab(t2["16"]), (0, 123_452))                             # 納税義務の免除を受けないこととなった場合の調整
        self.assertEqual((ab(t2["17"]), ab(t2["18"]), ab(t2["26"])), ((504_746, 774_042),) * 3)

    def test_fuhyo_1_3_and_forms(self):
        t1, f1, f2 = self.t1, self.f1, self.f2
        self.assertEqual((ab(t1["1-1"]), ab(t1["1"]), ab(t1["2"])),
                         ((12_138_888, 8_681_818), (12_138_000, 8_681_000), (757_411, 677_118)))
        self.assertEqual((f1["1"], f1["2"], f1["4"], f1["7"], f1["9"], f1["11"]),
                         (20_819_000, 1_434_529, 1_278_788, 1_278_788, 155_700, 155_700))
        self.assertEqual((f1["15"], f1["16"], f1["18"], f1["20"], f1["22"], f1["26"]),
                         (20_820_706, 21_170_706, 155_700, 43_900, 43_900, 199_600))
        self.assertEqual((f2["7"], f2["11"], f2["15"], f2["16"], f2["20"]), (20_820_706, 1_434_529, 757_411, 677_118, 155_700))

    def test_adjustment_only_with_full_deduction(self):
        raw = ippan()
        raw["sales"]["exempt"] = 5_000_000                                      # 課税売上割合 95％未満
        raw["deduction"] = "lump_sum"
        with self.assertRaisesRegex(ShohiOutOfScope, "⑯"):
            calculate(raw)
        raw = ippan()
        raw["exemption_adjustment"] = {"standard": -10_000}                     # 減算
        self.assertEqual(calculate(raw)["fuhyo_2_3"]["17"]["standard"], 774_042 - 133_452)


class SimplifiedExampleTest(unittest.TestCase):
    """簡易課税用の設例（国税商店。第2種・第4種）。付表5-3 22〜24ページ、付表4-3 28ページ、第一表 34ページ。"""

    def test_example(self):
        c = calculate(kani())
        t4, t5, f1 = c["fuhyo_4_3"], c["fuhyo_5_3"], c["form_1"]
        self.assertEqual((ab(t4["1-1"]), ab(t4["1"]), ab(t4["2"])),
                         ((9_481_481, 7_236_363), (9_481_000, 7_236_000), (591_614, 564_408)))
        self.assertEqual((t5["by_type"]["2"]["ratio"], t5["by_type"]["4"]["ratio"]), ("98.4", "1.5"))
        self.assertEqual((ab(t5["13"]), ab(t5["20"]), ab(t5["21"])),
                         ((591_644, 564_435), (473_291, 447_554), (473_291, 451_526)))
        self.assertEqual((t5["chosen"], ab(t5["37"])), ("21", (473_291, 451_526)))
        self.assertEqual((f1["1"], f1["2"], f1["4"], f1["9"], f1["15"], f1["16"], f1["20"], f1["26"]),
                         (16_717_000, 1_156_022, 924_817, 231_200, 16_717_844, 14_951_456, 65_200, 296_400))


class ExemptionAdjustmentInputTest(unittest.TestCase):
    def test_bad_inputs(self):
        for bad in (5, True, {"standard": 1.5}, {"standard": True}, {"other": 1}):
            raw = ippan()
            raw["exemption_adjustment"] = bad
            with self.assertRaises(ShohiInputError):
                calculate(raw)

    def test_negative_total_stops(self):
        raw = ippan()
        raw["exemption_adjustment"] = {"standard": -99_999_999}
        with self.assertRaisesRegex(ShohiOutOfScope, "⑰"):
            calculate(raw)

    def test_not_for_other_methods(self):
        for raw in (kani(), niwari(), sanwari()):
            raw["exemption_adjustment"] = {"standard": 1}
            with self.assertRaisesRegex(ShohiInputError, "一般課税の入力"):
                calculate(raw)

    def test_my_number_must_be_string(self):
        raw = ippan()
        raw["taxpayer"]["my_number"] = 123456789012
        with self.assertRaisesRegex(ShohiInputError, "my_number"):
            calculate(raw)


class TwoTenthsIndividualTest(unittest.TestCase):
    """2割特例の手引きの設例は個人事業者（国税太郎）。個人事業者の入力でも同じ数字になる。"""

    def test_example(self):
        f1 = calculate(niwari())["form_1"]
        self.assertEqual((f1["4"], f1["5"], f1["7"], f1["9"], f1["20"], f1["26"]), (363_956, 13_678, 377_634, 90_900, 25_600, 116_500))

    def test_individual_exclusions(self):
        raw = niwari()
        raw["two_tenths_checks"]["new_corporation"] = False                    # 法人だけの項目は書けない
        with self.assertRaisesRegex(ShohiInputError, "知らない項目キー"):
            calculate(raw)
        raw = niwari()
        del raw["two_tenths_checks"]["inheritance"]
        with self.assertRaisesRegex(ShohiInputError, "inheritance"):
            calculate(raw)
        raw = niwari()
        raw["two_tenths_checks"]["gold_bullion"] = True
        with self.assertRaisesRegex(ShohiOutOfScope, "地金"):
            calculate(raw)


class IndividualInputTest(unittest.TestCase):
    def test_period_is_calendar_year(self):
        raw = ippan()
        raw["period"] = {"start": "2026-04-01", "end": "2026-12-31"}
        with self.assertRaisesRegex(ShohiOutOfScope, "1月1日〜12月31日"):
            calculate(raw)

    def test_company_or_taxpayer(self):
        raw = ippan()
        raw["company"] = {"name": "x"}
        with self.assertRaisesRegex(ShohiInputError, "どちらか1つ"):
            calculate(raw)


class ThreeTenthsTest(unittest.TestCase):
    """3割特例（令和9年分・令和10年分。課税標準額に対する消費税額 × 70/100 を控除）。"""

    def test_calculation(self):
        c = calculate(sanwari())
        t, f1 = c["table"], c["form_1"]
        self.assertEqual(c["method"], "three_tenths")
        self.assertEqual((ab(t["2"]), ab(t["3"])), ((1_000_000, 6_000_000), (62_400, 468_000)))
        self.assertEqual(ab(t["7"]), (62_400 * 70 // 100, 468_000 * 70 // 100))
        self.assertEqual((f1["2"], f1["4"], f1["9"]), (530_400, 371_280, 159_100))   # 530,400 − 371,280 ＝ 159,120 → 百円未満切捨て
        self.assertEqual((f1["20"], f1["26"]), (44_800, 159_100 + 44_800))         # 159,100 × 22/78 ＝ 44,874 → 44,800
        self.assertTrue(any("e-Tax仕様未公表" in w for w in c["warnings"]))

    def test_xtx_stops(self):
        with self.assertRaisesRegex(XtxError, "e-Tax仕様未公表"):
            procedure(calculate(sanwari()))
        with self.assertRaisesRegex(XtxError, "e-Tax仕様未公表"):
            api.shohi_export(calculate(sanwari()), SCHEMA, datetime.date(2028, 2, 20))

    def test_2028_and_bad_debts(self):
        raw = sanwari()
        raw["period"] = {"start": "2028-01-01", "end": "2028-12-31"}
        self.assertEqual(calculate(raw)["form_1"]["26"], 203_900)
        raw["bad_debts"] = {"standard": 1}
        with self.assertRaisesRegex(ShohiOutOfScope, "貸倒れ"):
            calculate(raw)

    def test_requirements(self):
        raw = sanwari()
        raw["period"] = {"start": "2026-01-01", "end": "2026-12-31"}
        with self.assertRaisesRegex(ShohiOutOfScope, "2027年分・2028年分"):
            calculate(raw)
        raw = sanwari()
        raw["base_period_sales"] = 10_000_001
        with self.assertRaisesRegex(ShohiOutOfScope, "1,000万円"):
            calculate(raw)
        raw = sanwari()
        raw["three_tenths_checks"]["not_from_exemption"] = True
        with self.assertRaisesRegex(ShohiOutOfScope, "3割特例は使えません"):
            calculate(raw)
        raw = sanwari()
        del raw["three_tenths_checks"]["foreign_no_pe"]
        with self.assertRaisesRegex(ShohiInputError, "foreign_no_pe"):
            calculate(raw)
        raw = sanwari()
        raw["sales_returns"] = {"standard": 1}
        with self.assertRaisesRegex(ShohiOutOfScope, "返還等"):
            calculate(raw)

    def test_not_for_corporations(self):
        raw = load("kokuzei-taro-niwari")
        raw["method"] = "three_tenths"
        with self.assertRaisesRegex(ShohiOutOfScope, "個人事業者だけ"):
            calculate(raw)


class IndividualXtxTest(unittest.TestCase):
    def setUp(self):
        if not (SCHEMA / "19XMLスキーマ" / "shohi" / "RSH0010-260.xsd").exists():
            self.skipTest("公式XSD（消費税 個人）がありません")

    def check(self, raw: dict, key: str, vr: str, forms: tuple[str, ...]) -> str:
        c = api.shohi_calculate(raw)
        self.assertEqual((procedure(c)["key"], procedure(c)["vr"]), (key, vr))
        xml = api.shohi_export(c, SCHEMA, datetime.date(2027, 2, 20))
        self.assertEqual(api.validate_xtx(xml, SCHEMA, key), [])
        text = xml.decode("utf-8")
        self.assertIn(f'VR="{vr}"', text)
        for fid in forms:
            self.assertIn(f'about="#{fid}-1"', text)
        self.assertNotIn("kojinbango", text)                                   # 個人番号は書いていないので出さない
        return text

    def test_general(self):
        text = self.check(ippan(), "RSH0010", "26.0.0", ("SHA010", "SHB017", "SHB033"))
        for tag, v in (("DTE00330", "105300"), ("DTE00210", "123452"), ("AAK00130", "199600"), ("AAM00030", "19951")):
            self.assertIn(f"<{tag}>{v}</{tag}>", text)
        self.assertIn('<AAI00070 IDREF="NOZEISHA_YAGO" />', text)              # 名称又は屋号 → 屋号
        self.assertIn('<AAI00110 IDREF="NOZEISHA_NM" />', text)                # 代表者氏名又は氏名 → 氏名
        self.assertIn("<AAI00250>\n       <kubun_CD>2</kubun_CD>", text)        # 公金受取口座の利用 しない
        self.assertNotIn("DAIHYO", text)

    def test_simplified(self):
        text = self.check(kani(), "RSH0030", "26.0.0", ("SHA020", "SHB047", "SHB067"))
        self.assertIn("<ABJ00130>296400</ABJ00130>", text)
        self.assertIn('<ABH00070 IDREF="NOZEISHA_YAGO" />', text)

    def test_two_tenths_without_trade_name(self):
        text = self.check(niwari(), "RSH0010", "26.0.0", ("SHA010", "SHB070"))
        self.assertIn("<AAK00130>116500</AAK00130>", text)
        self.assertNotIn("<AAI00070", text)                                     # 屋号がなければ「名称又は屋号」は空欄
        self.assertIn("<AAM00020>\n       <kubun_CD>8</kubun_CD>", text)

    def test_older_year_uses_232(self):
        raw = ippan()
        raw["period"] = {"start": "2025-01-01", "end": "2025-12-31"}
        raw["non_invoice_purchases"] = [{"from": "2025-01-01", "to": "2025-12-31", "standard": 1_925_000}]
        self.check(raw, "RSH0010-232", "23.2.0", ("SHA010", "SHB017", "SHB033"))

    def test_older_year_simplified_and_two_tenths(self):
        raw = kani()
        raw["period"] = {"start": "2024-01-01", "end": "2024-12-31"}
        self.check(raw, "RSH0030-232", "23.2.0", ("SHA020", "SHB047", "SHB067"))
        raw = niwari()
        raw["period"] = {"start": "2025-01-01", "end": "2025-12-31"}
        self.check(raw, "RSH0010-232", "23.2.0", ("SHA010", "SHB070"))

    def test_2027_not_published_and_before_2023(self):
        for make in (kani, ippan):
            raw = make()
            raw["period"] = {"start": "2027-01-01", "end": "2027-12-31"}
            for e in raw.get("non_invoice_purchases", []):
                e["from"], e["to"] = "2027-01-01", "2027-12-31"
            with self.assertRaisesRegex(XtxError, "未公表"):
                procedure(api.shohi_calculate(raw))
        raw = kani()
        raw["period"] = {"start": "2022-01-01", "end": "2022-12-31"}
        with self.assertRaisesRegex(XtxError, "令和5年分以後"):
            procedure(api.shohi_calculate(raw))

    def test_my_number(self):
        raw = ippan()
        raw["taxpayer"]["my_number"] = "000000000000"                         # 架空の値（形だけ）
        text = api.shohi_export(api.shohi_calculate(raw), SCHEMA, datetime.date(2027, 2, 20)).decode("utf-8")
        self.assertIn("<gen:kojinbango>000000000000</gen:kojinbango>", text)
        self.assertIn('<AAI00080 IDREF="NOZEISHA_BANGO" />', text)


if __name__ == "__main__":
    unittest.main()
