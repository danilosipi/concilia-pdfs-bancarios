import unittest
from datetime import date
from decimal import Decimal
from unittest.mock import patch, MagicMock

from concilia_pdfs.parsers.organize_parser import parse_organize_pdf


class TestOrganizzeGroupedLayout(unittest.TestCase):
    def parse(self, *pages):
        with patch("concilia_pdfs.parsers.organize_parser.open_pdf") as opener:
            pdf = opener.return_value.__enter__.return_value
            pdf.pages = []
            for content in pages:
                page = MagicMock()
                page.extract_text.return_value = content
                page.extract_tables.return_value = []
                pdf.pages.append(page)
            return list(parse_organize_pdf("1234.pdf"))

    def test_grouped_multipage_with_credit_and_duplicates(self):
        rows = self.parse(
            "Fatura Janeiro 2027\nFecha em 09/01/2027\nLançamentos\n"
            "QUI, 31 DEZ -30,00\nLoja 2/3\n-20,00\nCompras\n"
            "Loja 2/3\n-20,00\nCompras",
            "09/01/2027, 12:00 Organizze\nEstorno\n10,00\nCompras\n"
            "SEX, 1 JAN -5,00\nOutra loja\n-5,00\nPets",
        )
        self.assertEqual(len(rows), 4)
        self.assertEqual([r.amount for r in rows], [
            Decimal("20"), Decimal("20"), Decimal("-10"), Decimal("5")
        ])
        self.assertEqual(rows[0].tx_date, date(2026, 12, 31))
        self.assertEqual(rows[-1].tx_date, date(2027, 1, 1))
        self.assertEqual(rows[0].description_raw, "Loja 2/3")
        self.assertEqual(rows[0].card_final, "1234")

    def test_subtotal_mismatch(self):
        with self.assertRaisesRegex(ValueError, "subtotal divergente"):
            self.parse("Fecha em 09/01/2027\nSEX, 1 JAN -30,00\nLoja\n-10,00\nCompras")

    def test_legacy_text(self):
        rows = self.parse("01/01/2027 Loja Compras R$ -10,00")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].amount, Decimal("10"))
        self.assertEqual(rows[0].description_raw, "Loja")


if __name__ == "__main__":
    unittest.main()
