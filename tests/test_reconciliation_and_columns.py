import unittest
from datetime import date
from decimal import Decimal

from concilia_pdfs.core.models import Transaction, Source
from concilia_pdfs.core.reconciliation import pair_alterations, reconcile_transactions
from concilia_pdfs.parsers.btg_parser import _same_column


def _tx(
    card: str,
    day: date,
    desc_raw: str,
    desc_norm: str,
    amount: str,
    source: Source = Source.BTG,
) -> Transaction:
    return Transaction(
        card_final=card,
        source=source,
        tx_date=day,
        description_raw=desc_raw,
        description_norm=desc_norm,
        amount=Decimal(amount),
    )


class TestSameColumn(unittest.TestCase):
    def test_same_column_left_vs_right(self):
        mid = 300.0
        left = {"x0": 39.0, "x1": 273.0}
        left_conv = {"x0": 116.0, "x1": 273.0}
        right_conv = {"x0": 388.0, "x1": 545.0}
        self.assertTrue(_same_column(left, left_conv, mid))
        self.assertFalse(_same_column(left, right_conv, mid))


class TestAlterationAndCapCut(unittest.TestCase):
    def test_notion_becomes_alterar(self):
        btg = [
            _tx(
                "0315",
                date(2026, 10, 10),
                "Notion Fu8dto48-0002 (Internacional)",
                "notion fu8dto480002",
                "90.87",
                Source.BTG,
            )
        ]
        org = [
            _tx(
                "0315",
                date(2026, 10, 10),
                "Notion (Internacional) dstudium",
                "notion internacional dstudium",
                "64.85",
                Source.ORGANIZE,
            )
        ]
        alterations, missing, extra = pair_alterations(btg, org)
        self.assertEqual(len(alterations), 1)
        self.assertEqual(alterations[0].btg.amount, Decimal("90.87"))
        self.assertEqual(alterations[0].organize.amount, Decimal("64.85"))
        self.assertEqual(missing, [])
        self.assertEqual(extra, [])

    def test_capcut_same_amount_matches(self):
        btg = [
            _tx("0315", date(2026, 10, 13), "Cap Cut", "cap cut", "32.90", Source.BTG)
        ]
        org = [
            _tx(
                "0315",
                date(2026, 10, 13),
                "Google * CapCut dstudium",
                "google capcut dstudium",
                "32.90",
                Source.ORGANIZE,
            )
        ]
        result = reconcile_transactions(btg, org)["0315"]
        self.assertEqual(result.missing_in_organize, [])
        self.assertEqual(result.extra_in_organize, [])
        self.assertEqual(result.alterations, [])


if __name__ == "__main__":
    unittest.main()
