"""OpenTax 会計（opentax.kaikei）。架空の会社の帳簿（tests/cases/kaikei-sample/book.json）。"""

import copy
import json
import unittest
from pathlib import Path

from opentax import journal, kaikei
from opentax.kaikei import report
from opentax.red import uchiwake

BOOK = json.loads((Path(__file__).resolve().parents[1] / "cases" / "kaikei-sample" / "book.json").read_text(encoding="utf-8"))


class KaikeiTest(unittest.TestCase):
    def book(self):
        return copy.deepcopy(BOOK)

    def test_depreciation_amounts(self):
        rows = {r["name"]: r for r in kaikei.depreciation(self.book())["rows"]}
        # 定率法 6年（200%定率法 0.333）: 1,334,667×0.333＝444,444.1 → 444,444（法人は1円未満切り捨て）
        self.assertEqual(rows["営業車"]["amount"], 444_444)
        self.assertEqual(rows["営業車"]["book_end"], 890_223)
        # 定額法 4年（0.250）・10月に供用: 600,000×0.250×6/12＝75,000
        self.assertEqual(rows["パソコン・サーバー"]["amount"], 75_000)
        self.assertEqual(rows["パソコン・サーバー"]["book_begin"], 0)

    def test_trial_balance_after_depreciation(self):
        b = kaikei.with_depreciation(self.book())
        tb = kaikei.trial_balance(b)
        self.assertTrue(tb["balanced"])
        bal = {r["name"]: r["closing"] for r in tb["rows"]}
        self.assertEqual(bal["減価償却費"], 519_444)
        self.assertEqual(bal["車両運搬具"], 890_223)
        self.assertEqual(bal["工具器具備品"], 525_000)
        self.assertEqual(bal["普通預金"], 3_000_000 + 1_500_000 - 400_000 - 255_000 - 134_667 - 600_000 + 2_000_000 - 120_000)
        self.assertEqual(bal["期末商品棚卸高"], 80_000)
        self.assertEqual(kaikei.asset_check(b), [])
        self.assertEqual(kaikei.class_check(b), [])

    def test_depreciation_entries_are_replaced(self):
        b = kaikei.with_depreciation(kaikei.with_depreciation(self.book()))
        auto = [e for e in b["entries"] if e.get("auto") == kaikei.AUTO_DEP]
        self.assertEqual(len(auto), 2)

    def test_asset_check_without_depreciation(self):
        msgs = kaikei.asset_check(self.book())
        self.assertTrue(any("車両運搬具" in m for m in msgs))

    def test_unbalanced_entry_stops(self):
        b = self.book()
        b["entries"].append({"date": "2026-08-01", "lines": [{"side": "dr", "account": "消耗品費", "amount": 1000},
                                                             {"side": "cr", "account": "現金", "amount": 900}]})
        with self.assertRaisesRegex(kaikei.KaikeiError, "合いません"):
            kaikei.trial_balance(b)

    def test_unknown_account_and_period(self):
        b = self.book()
        b["entries"].append({"date": "2026-08-01", "dr": "なぞの科目", "cr": "現金", "amount": 1})
        with self.assertRaisesRegex(kaikei.KaikeiError, "なぞの科目"):
            kaikei.entries(b)
        b = self.book()
        b["entries"].append({"date": "2027-04-01", "dr": "消耗品費", "cr": "現金", "amount": 1})
        with self.assertRaisesRegex(kaikei.KaikeiError, "会計期間"):
            kaikei.entries(b)

    def test_opening_must_balance(self):
        b = self.book()
        b["opening"]["現金"] += 1
        with self.assertRaisesRegex(kaikei.KaikeiError, "期首残高"):
            kaikei.trial_balance(b)

    def test_custom_account(self):
        b = self.book()
        b["accounts"].append({"code": "633", "name": "研修費", "class": "販管費"})
        b["entries"].append({"date": "2026-08-01", "dr": "研修費", "cr": "現金", "amount": 5000})
        self.assertEqual({r["name"]: r["closing"] for r in kaikei.trial_balance(b)["rows"]}["研修費"], 5000)

    def test_ledger_running_balance(self):
        rows = kaikei.ledger(self.book(), "普通預金")
        self.assertEqual(rows[0]["balance"], 3_000_000)
        self.assertEqual(rows[-1]["balance"], kaikei.trial_balance(self.book())["rows"][1]["closing"])
        pay = next(r for r in rows if r["memo"] == "6月分給料")
        self.assertEqual((pay["counter"], pay["credit"]), ("給料手当", 255_000))

    def test_exports_read_by_existing_readers(self):
        b = kaikei.with_depreciation(self.book())
        accs = {a.name: a.balance for a in uchiwake.parse_balance(kaikei.balance_csv(b))}
        self.assertEqual(accs["減価償却費"], 519_444)
        self.assertEqual(accs["売上高"], 3_500_000)
        j = journal.read(kaikei.journal_csv(b))
        self.assertEqual({a.name: a.balance for a in j["accounts"]}["売上高"], 3_500_000)
        m = kaikei.monthly(b)
        self.assertEqual(m["rows"]["売上高"], {(2026, 4): 1_500_000, (2026, 12): 2_000_000})

    def test_red_depreciation_rows(self):
        rows = kaikei.red_depreciation(self.book())
        car = next(r for r in rows if r["name"] == "営業車")
        self.assertEqual((car["book_end"], car["expensed"], car["prior_excess"]), (890_223, 444_444, 0))

    def test_report_html(self):
        h = report.build(self.book())
        for word in ("残高試算表", "固定資産台帳", "決算書", "総勘定元帳", "仕訳帳", "519,444"):
            self.assertIn(word, h)

    def test_individual(self):
        b = self.book()
        b["company"]["kind"] = "個人"
        b["opening"] = {"普通預金": 1_000_000, "車両運搬具": 1_334_667, "資本金": 2_334_667}
        b["entries"] = [e for e in b["entries"] if e.get("no") != 5]
        rows = {r["name"]: r for r in kaikei.depreciation(b)["rows"]}
        # 個人は1円未満切り上げ（所得税のタックスアンサーの計算例）: 444,444.1 → 444,445
        self.assertEqual(rows["営業車"]["amount"], 444_445)
        self.assertNotIn("<h2>決算書</h2>", report.build(b))


if __name__ == "__main__":
    unittest.main()
