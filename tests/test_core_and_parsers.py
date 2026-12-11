import unittest
from decimal import Decimal

# Test amount_equal from reconciliation core
from concilia_pdfs.core.reconciliation import amount_equal
from concilia_pdfs.utils.normalization import tokenize_relevant, has_context_match

# Test regex from parsers (nomes/contratos efetivos do código)
from concilia_pdfs.parsers.btg_parser import (
    CARD_SECTION_RE,
    TX_DEBIT_RE,
    TX_CREDIT_RE,
    INTERNATIONAL_BASE_RE,
    CONVERSION_RE,
)
from concilia_pdfs.parsers.organize_parser import (
    CARD_FINAL_FROM_TEXT_RE,
    ORGANIZE_LINE_RE,
    NEW_DAY_RE,
)


class TestCoreAndParsers(unittest.TestCase):

    def test_amount_equal(self):
        """Tests the amount_equal function for Decimal comparison."""
        self.assertTrue(amount_equal(Decimal("100.00"), Decimal("100.00")))
        self.assertTrue(amount_equal(Decimal("100.00"), Decimal("100.009")))
        self.assertTrue(amount_equal(Decimal("100.00"), Decimal("99.991")))
        self.assertFalse(amount_equal(Decimal("100.00"), Decimal("100.02")))
        self.assertFalse(amount_equal(Decimal("100.00"), Decimal("99.98")))
        # Test with custom tolerance
        self.assertTrue(
            amount_equal(Decimal("100"), Decimal("100.5"), tol=Decimal("0.5"))
        )
        self.assertFalse(
            amount_equal(Decimal("100"), Decimal("100.51"), tol=Decimal("0.5"))
        )

    def test_tokenize_relevant(self):
        self.assertEqual(
            tokenize_relevant("Spotify do Cartão da Cristina"),
            {"spotify"}
        )
        self.assertEqual(
            tokenize_relevant("Spotify Aplicativos"),
            {"spotify"}
        )
        self.assertEqual(
            tokenize_relevant("Serasa Compras"),
            {"serasa"}
        )

    def test_has_context_match(self):
        self.assertTrue(has_context_match("Spotify", "Spotify Aplicativos"))
        self.assertTrue(has_context_match("Spotify", "Spotify do Cartão da Cristina"))
        self.assertFalse(has_context_match("Serasa", "Spotify Aplicativos"))
        self.assertFalse(has_context_match("Uber", "Netflix Televisão"))

    def test_btg_regex(self):
        """Valida regex do BTG contra o contrato efetivo dos parsers."""
        # Seção de cartão exige o prefixo "Lançamentos do cartão"
        card_line = "Lançamentos do cartão Final 1748"
        self.assertIsNotNone(CARD_SECTION_RE.search(card_line))
        self.assertEqual(CARD_SECTION_RE.search(card_line).group(1), "1748")
        self.assertIsNone(
            CARD_SECTION_RE.search("Fatura finalizada do seu cartão Final 1748")
        )

        # Débito: valor após R$ sem sinal (sinal negativo no PDF usa TX_CREDIT_RE)
        debit = TX_DEBIT_RE.match("15 Fev PAG*Prefeitura A R$ 15,50")
        self.assertIsNotNone(debit)
        self.assertEqual(debit.group(1), "15 Fev")
        self.assertEqual(debit.group(2), "PAG*Prefeitura A")
        self.assertEqual(debit.group(3), "15,50")

        credit = TX_CREDIT_RE.match("15 Fev PAG*Prefeitura A - R$ 15,50")
        self.assertIsNotNone(credit)
        self.assertEqual(credit.group(1), "15 Fev")
        self.assertEqual(credit.group(2), "PAG*Prefeitura A")
        self.assertEqual(credit.group(3), "15,50")

        # Internacional
        line_intl = "12 Fev UBER TRIP HELP.UBER.COM PEN 99,50"
        match_intl = INTERNATIONAL_BASE_RE.match(line_intl)
        self.assertIsNotNone(match_intl)
        self.assertEqual(match_intl.group(1), "12 Fev")
        self.assertEqual(match_intl.group(2), "UBER TRIP HELP.UBER.COM")
        self.assertEqual(match_intl.group(3), "PEN")
        self.assertEqual(match_intl.group(4), "99,50")

        # Conversão
        line_conv = "Conversão para Real - R$ 81,14"
        match_conv = CONVERSION_RE.search(line_conv)
        self.assertIsNotNone(match_conv)
        self.assertEqual(match_conv.group(1), "81,14")

    def test_organize_regex(self):
        """Valida regex do Organize (layout legado e cabeçalho do layout agrupado)."""
        self.assertIsNotNone(CARD_FINAL_FROM_TEXT_RE.search("Cartão de Crédito Final 1748"))
        self.assertEqual(CARD_FINAL_FROM_TEXT_RE.search("Meu Cartão Final 1748").group(1), "1748")

        # Layout legado exige o marcador R$
        line = "20/02/2024 Uber R$ 15,30"
        match = ORGANIZE_LINE_RE.match(line)
        self.assertIsNotNone(match)
        self.assertEqual(match.group(1), "20/02/2024")
        self.assertEqual(match.group(2), "Uber")
        self.assertEqual(match.group(3), "15,30")

        line_with_category = "04/02/2026 Omercadeiroiii Mercado R$ -19,99"
        match_cat = ORGANIZE_LINE_RE.match(line_with_category)
        self.assertIsNotNone(match_cat)
        self.assertEqual(match_cat.group(1), "04/02/2026")
        self.assertEqual(match_cat.group(2), "Omercadeiroiii Mercado")
        self.assertEqual(match_cat.group(3), "-19,99")

        # Sem R$: fora do contrato do layout legado
        self.assertIsNone(ORGANIZE_LINE_RE.match("20/02/2024 Uber Eats 15,30"))

        line_negative = "21/02/2024 Estorno Spotify R$ -59,90"
        match_negative = ORGANIZE_LINE_RE.match(line_negative)
        self.assertIsNotNone(match_negative)
        self.assertEqual(match_negative.group(3), "-59,90")

        # Cabeçalho do layout agrupado novo
        header = NEW_DAY_RE.fullmatch("QUI, 31 DEZ -30,00")
        self.assertIsNotNone(header)
        self.assertEqual(header.group(1).upper(), "QUI")
        self.assertEqual(header.group(2), "31")
        self.assertEqual(header.group(3).upper(), "DEZ")
        self.assertIsNone(header.group(4))
        self.assertEqual(header.group(5), "-30,00")

        header_year = NEW_DAY_RE.fullmatch("SEX, 24 OUT 0206 -181,19")
        self.assertIsNotNone(header_year)
        self.assertEqual(header_year.group(4), "0206")
        self.assertEqual(header_year.group(5), "-181,19")

if __name__ == '__main__':
    unittest.main()
