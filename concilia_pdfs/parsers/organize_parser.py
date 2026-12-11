# concilia_pdfs/parsers/organize_parser.py
import re
from datetime import date, timedelta
from decimal import Decimal
from typing import Iterator, Optional
import logging
from pathlib import Path

from concilia_pdfs.core.models import Transaction, Source
from concilia_pdfs.utils.normalization import MONTH_MAP, normalize_text, parse_brl_value, parse_date
from concilia_pdfs.utils.pdf_open import open_pdf

CARD_FINAL_FROM_FILENAME_RE = re.compile(r"final_(\d{4})", re.IGNORECASE)
CARD_FINAL_FROM_TEXT_RE = re.compile(r"Final\s+(\d{4})", re.IGNORECASE)

# Linha típica do Organize:
# 04/02/2026 Omercadeiroiii Mercado R$ -19,99
ORGANIZE_LINE_RE = re.compile(
    r"^(\d{2}/\d{2}/\d{2,4})\s+(.+?)\s+R\$\s*(-?[\d.,]+)\s*$"
)

# Categorias conhecidas para remover da descrição
KNOWN_CATEGORIES = {
    "Mercado", "Bares e restaurantes", "Alimentação", "Assinaturas e serviços",
    "Aplicativos", "Combustível", "Viagem", "Manutenção", "Saúde", "Educação",
    "Transporte", "Lazer", "Compras", "Serviços", "Outros"
}

def _clean_description(desc_raw: str) -> str:
    """Remove categoria conhecida do final da descrição."""
    desc = desc_raw.strip()
    for cat in KNOWN_CATEGORIES:
        if desc.endswith(f" {cat}"):
            return desc[:-len(f" {cat}")].strip()
    return desc

def _detect_card_final(filename: str, full_text: str) -> Optional[str]:
    # 1) nome do arquivo "1748.pdf"
    stem = Path(filename).stem.strip()
    if stem.isdigit() and len(stem) == 4:
        return stem

    # 2) nome "final_1748.pdf"
    m = CARD_FINAL_FROM_FILENAME_RE.search(filename)
    if m:
        return m.group(1)

    # 3) fallback no texto
    m = CARD_FINAL_FROM_TEXT_RE.search(full_text or "")
    if m:
        return m.group(1)

    return None

def _create_transaction(
    card_final: str,
    date_str: str,
    desc_raw: str,
    amount_str: str,
    raw_lines: list[str],
) -> Optional[Transaction]:
    tx_date = parse_date(date_str)
    amount = parse_brl_value(amount_str)

    if tx_date is None or amount is None:
        return None

    # Organize vem invertido vs BTG -> normalizar invertendo
    amount = amount * -1
    logging.debug(f"[AMOUNT PARSED] raw={amount_str} final={amount}")

    return Transaction(
        card_final=card_final,
        source=Source.ORGANIZE,
        tx_date=tx_date,
        description_raw=desc_raw.strip(),
        description_norm=normalize_text(desc_raw),
        amount=amount,
        raw_lines=raw_lines,
    )


# Ano opcional: PDF às vezes traz "SEX, 24 OUT 0206 -181,19" (2026 corrompido).
NEW_DAY_RE = re.compile(
    r"^(SEG|TER|QUA|QUI|SEX|S[ÁA]B|DOM),\s+(\d{1,2})\s+([A-Z]{3})(?:\s+(\d{2,4}))?\s+([+-]?[\d.]+,\d{2})$",
    re.IGNORECASE,
)
NEW_AMOUNT_RE = re.compile(r"^([+-]?[\d.]+,\d{2})$")
CLOSING_RE = re.compile(r"Fecha em\s+(\d{2}/\d{2}/\d{4})", re.IGNORECASE)
DUE_RE = re.compile(r"vence em\s+(\d{2}/\d{2}/\d{4})", re.IGNORECASE)
WEEKDAYS = {"SEG": 0, "TER": 1, "QUA": 2, "QUI": 3, "SEX": 4, "SÁB": 5, "SAB": 5, "DOM": 6}
# Organizze às vezes lista lançamentos após o fechamento e antes do vencimento.
POST_CLOSING_GRACE_DAYS = 14


def _invoice_date_limit(closing: date, due: Optional[date]) -> date:
    """Limite superior para datas de lançamento da fatura."""
    limit = closing + timedelta(days=POST_CLOSING_GRACE_DAYS)
    if due and due > limit:
        limit = due
    return limit


def _normalize_year_hint(raw: Optional[str]) -> Optional[int]:
    """Normaliza ano impresso no cabeçalho. Retorna None se ilegível (ex.: 0206)."""
    if not raw:
        return None
    token = raw.strip()
    try:
        year = int(token)
    except ValueError:
        return None
    if year < 100:
        year += 2000
    if 1990 <= year <= 2100:
        return year
    return None


def _resolve_group_date(
    weekday: str,
    day: str,
    month: str,
    closing: date,
    date_limit: Optional[date] = None,
    year_hint: Optional[str] = None,
) -> date:
    # Parcelas podem ter data de compra anterior ao ano da fatura.
    # Também há casos reais com data entre fechamento e vencimento (ex.: SEX 11 DEZ
    # em fatura que fecha em 08/12 e vence em 13/12).
    upper = date_limit or closing
    target_weekday = WEEKDAYS[weekday.upper()]
    month_num = MONTH_MAP.get(month.lower(), 0)

    hint_year = _normalize_year_hint(year_hint)
    if hint_year is not None:
        hinted = parse_date(f"{int(day):02d}/{month_num:02d}/{hint_year}")
        if hinted and hinted <= upper:
            if hinted.weekday() != target_weekday:
                logging.warning(
                    f"[Organizze] Weekday divergente no cabeçalho "
                    f"{weekday}, {day} {month} {year_hint}: usando ano impresso {hint_year}"
                )
            return hinted

    # Ano OCR corrompido (ex.: "0206"): não contaminar grupo anterior; usar ano da fatura.
    if year_hint is not None and hint_year is None:
        fallback = parse_date(f"{int(day):02d}/{month_num:02d}/{closing.year}")
        if fallback and fallback <= upper:
            logging.warning(
                f"[Organizze] Ano ilegível no cabeçalho "
                f"{weekday}, {day} {month} {year_hint}: usando ano da fatura {closing.year}"
            )
            return fallback

    for year in range(closing.year, closing.year - 3, -1):
        candidate = parse_date(f"{int(day):02d}/{month_num:02d}/{year}")
        if candidate and candidate <= upper and candidate.weekday() == target_weekday:
            return candidate
    raise ValueError(f"[Organizze] Data de lançamento incompatível: {weekday}, {day} {month}")


def _parse_grouped_layout(full_text: str, card_final: str) -> Iterator[Transaction]:
    closing_match = CLOSING_RE.search(full_text)
    closing = parse_date(closing_match.group(1)) if closing_match else None
    if closing is None:
        raise ValueError("[Organizze] Data de fechamento não encontrada")
    due_match = DUE_RE.search(full_text)
    due = parse_date(due_match.group(1)) if due_match else None
    date_limit = _invoice_date_limit(closing, due)
    group_date = None
    expected = Decimal(0)
    actual = Decimal(0)
    description: list[str] = []
    awaiting_category = False
    group_count = 0
    transactions: list[Transaction] = []

    def validate_group():
        if group_date is not None and (description or awaiting_category or not group_count or actual != expected):
            raise ValueError(f"[Organizze] Grupo incompleto ou subtotal divergente em {group_date}")

    for raw in full_text.splitlines():
        line = raw.strip()
        if not line or line.startswith("https://") or re.match(r"^\d{2}/\d{2}/\d{4},\s+\d{2}:\d{2}\s+Organizze$", line) or line == "Respeite o meio ambiente.":
            continue
        header = NEW_DAY_RE.fullmatch(line)
        if header:
            validate_group()
            weekday, day, month, year_hint, subtotal = header.groups()
            group_date = _resolve_group_date(
                weekday, day, month, closing, date_limit, year_hint
            )
            expected = parse_brl_value(subtotal)
            actual = Decimal(0)
            group_count = 0
            continue
        if group_date is None:
            continue
        if awaiting_category:
            awaiting_category = False
            continue
        amount = NEW_AMOUNT_RE.fullmatch(line)
        if amount:
            if not description:
                raise ValueError("[Organizze] Valor sem descrição")
            desc = " ".join(description)
            tx = _create_transaction(card_final, group_date.strftime("%d/%m/%Y"), desc, amount.group(1), [*description, line])
            if tx is None:
                raise ValueError("[Organizze] Lançamento inválido")
            transactions.append(tx)
            actual += parse_brl_value(amount.group(1))
            group_count += 1
            description.clear()
            awaiting_category = True
        else:
            description.append(line)
    validate_group()
    yield from transactions


def parse_organize_pdf(pdf_path: str, pdf_password: Optional[str] = None) -> Iterator[Transaction]:
    logging.debug(f"Iniciando análise do PDF do Organize: {pdf_path}")
    filename = Path(pdf_path).name

    with open_pdf(pdf_path, password=pdf_password) as pdf:
        full_text = "\n".join((page.extract_text() or "") for page in pdf.pages)
        card_final = _detect_card_final(filename, full_text)

        if not card_final:
            logging.error(f"[Organize] Não foi possível determinar o final do cartão para '{filename}'. Pulando.")
            return

        logging.debug(f"[CARD DETECTED] {card_final}")

        if any(NEW_DAY_RE.fullmatch(line.strip()) for line in full_text.splitlines()):
            yield from _parse_grouped_layout(full_text, card_final)
            return

        all_transactions: list[Transaction] = []
        seen_transactions: set[tuple] = set()

        def add_transaction(tx: Transaction) -> None:
            key = (tx.tx_date, tx.description_norm, str(tx.amount))
            if key in seen_transactions:
                return
            seen_transactions.add(key)
            all_transactions.append(tx)
            logging.debug(
                f"[ORG TX] card={tx.card_final} date={tx.tx_date} amount={tx.amount} raw='{tx.description_raw}' norm='{tx.description_norm}'"
            )
            if "spotify" in tx.description_norm:
                logging.debug(f"[DEBUG SPOTIFY] Encontrado no Organize: {tx}")

        for page in pdf.pages:
            parsed_from_tables = 0

            # 1) tenta tabelas
            tables = page.extract_tables() or []
            for table in tables:
                # pode ser tabela de cabeçalho (saldo/total). Só processa linhas que pareçam transação.
                for row in table:
                    if not row or len(row) < 2:
                        continue

                    # data tem que ser dd/mm/yyyy
                    date_cell = (row[0] or "").strip()
                    if not re.match(r"^\d{2}/\d{2}/\d{2,4}$", date_cell):
                        continue

                    # tenta achar valor em alguma célula
                    amount_cell = None
                    for cell in reversed(row):
                        if cell is None:
                            continue
                        s = str(cell).strip()
                        if not s:
                            continue
                        # pode vir "-19,99" ou "R$ -19,99"
                        s2 = s.replace("R$", "").strip()
                        if re.match(r"^-?[\d.,]+$", s2):
                            amount_cell = s2
                            break

                    if not amount_cell:
                        continue

                    logging.warning("[ORGANIZE PARSER] usando fluxo TABULAR")
                    logging.warning(f"[ROW RAW] {row}")
                    logging.warning(f"[ROW LEN] {len(row)}")
                    logging.warning(f"[ROW COL 0] {row[0] if len(row) > 0 else None}")
                    logging.warning(f"[ROW COL 1] {row[1] if len(row) > 1 else None}")
                    logging.warning(f"[ROW COL 2] {row[2] if len(row) > 2 else None}")
                    logging.warning(f"[ROW COL 3] {row[3] if len(row) > 3 else None}")

                    # descrição: usa apenas a primeira coluna textual após a data (ignorando categoria)
                    desc_cell = (str(row[1] or "").strip()) if len(row) > 1 else ""
                    desc_clean = _clean_description(desc_cell)
                    category_ignored = (str(row[2] or "").strip()) if len(row) > 2 else ""

                    if not desc_clean:
                        continue

                    tx = _create_transaction(card_final, date_cell, desc_clean, amount_cell, [str(row)])
                    if tx:
                        add_transaction(tx)
                        parsed_from_tables += 1

            # 2) fallback por texto para capturar lançamentos não extraídos pela tabela
            page_text = page.extract_text() or ""
            for line in page_text.splitlines():
                line = line.strip()
                if not line:
                    continue

                m = ORGANIZE_LINE_RE.match(line)
                if not m:
                    continue

                date_str, desc_raw, amount_str = m.groups()
                desc_clean = _clean_description(desc_raw)
                tx = _create_transaction(card_final, date_str, desc_clean, amount_str, [line])
                if tx:
                    add_transaction(tx)

        logging.debug(f"[Organize] Arquivo={filename} card_final={card_final} transacoes_extraidas={len(all_transactions)}")
        yield from all_transactions
