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

    def test_transaction_between_closing_and_due(self):
        """Organizze pode listar lançamento após o fechamento e antes do vencimento."""
        rows = self.parse(
            "Fatura Dezembro 2026\n"
            "Fecha em 08/12/2026 · vence em 13/12/2026\n"
            "Lançamentos\n"
            "SEX, 11 DEZ -16,90\n"
            "Mensalidade Seguros BTG\n"
            "-16,90\n"
            "Assinaturas e serviços\n"
            "DOM, 6 DEZ -76,96\n"
            "Omercadeiroiii\n"
            "-76,96\n"
            "Mercado"
        )
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0].tx_date, date(2026, 12, 11))
        self.assertEqual(rows[0].amount, Decimal("16.90"))
        self.assertEqual(rows[0].description_raw, "Mensalidade Seguros BTG")
        self.assertEqual(rows[1].tx_date, date(2026, 12, 6))
        self.assertEqual(rows[1].amount, Decimal("76.96"))

    def test_header_with_corrupted_year_token(self):
        """Cabeçalho com ano OCR corrompido não pode contaminar o grupo anterior."""
        rows = self.parse(
            "Fatura Novembro 2026\n"
            "Fecha em 08/11/2026 · vence em 13/11/2026\n"
            "Lançamentos\n"
            "QUA, 20 MAI -165,34\n"
            "Clawmasters 6/12\n"
            "-165,34\n"
            "Educação\n"
            "SEX, 24 OUT 0206 -181,19\n"
            "Uber (Internacional) - US$ 33,93\n"
            "-181,19\n"
            "Viagem"
        )
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0].tx_date, date(2026, 5, 20))
        self.assertEqual(rows[0].amount, Decimal("165.34"))
        self.assertEqual(rows[0].description_raw, "Clawmasters 6/12")
        # 24/10/2026 (ano 0206 -> 2026), mesmo com weekday divergente no PDF
        self.assertEqual(rows[1].tx_date, date(2026, 10, 24))
        self.assertEqual(rows[1].amount, Decimal("181.19"))
        self.assertEqual(rows[1].description_raw, "Uber (Internacional) - US$ 33,93")


if __name__ == "__main__":
    unittest.main()
