# concilia_pdfs/reporting/excel_writer.py
import logging
from pathlib import Path
from decimal import Decimal
from typing import List, Dict

import pandas as pd

from concilia_pdfs.core.models import Transaction
from concilia_pdfs.core.reconciliation import AlterationPair, ReconciliationResult


def _to_float(d: Decimal | None) -> float | None:
    return float(d) if d is not None else None


def _tx_to_row(
    action: str,
    tx: Transaction,
    *,
    valor_anterior: float | None = None,
) -> dict:
    return {
        "acao": action,  # INCLUIR / EXCLUIR / ALTERAR
        "cartao": tx.card_final,
        "data": tx.tx_date,
        "descricao": tx.description_raw,
        "valor_brl": _to_float(tx.amount),
        "valor_anterior": valor_anterior,
        "fonte": tx.source.value if hasattr(tx.source, "value") else str(tx.source),
        "moeda": getattr(tx, "foreign_currency", None),
        "valor_estrangeiro": _to_float(getattr(tx, "foreign_amount", None)),
    }


def _alter_to_row(pair: AlterationPair) -> dict:
    """Um único lançamento: valor anterior (Organize) e valor novo (BTG)."""
    btg = pair.btg
    org = pair.organize
    row = _tx_to_row("ALTERAR", btg, valor_anterior=_to_float(org.amount))
    row["descricao_organize"] = org.description_raw
    return row


def _generate_csv_fallback(
    card_final: str,
    result: ReconciliationResult,
    output_dir: Path,
):
    """Fallback: gera CSVs separados se Excel falhar."""
    logging.warning(f"[CSV FALLBACK] Gerando CSVs para cartão {card_final}")

    alter_rows = [_alter_to_row(p) for p in result.alterations]

    # BTG sem match
    btg_rows = [_tx_to_row("INCLUIR", tx) for tx in result.missing_in_organize]
    if btg_rows:
        df_btg = pd.DataFrame(btg_rows)
        csv_path = output_dir / f"{card_final}_btg_sem_match.csv"
        df_btg.to_csv(csv_path, index=False, encoding="utf-8")
        logging.info(f"[CSV] Gerado: {csv_path}")

    # Organize sem match
    org_rows = [_tx_to_row("EXCLUIR", tx) for tx in result.extra_in_organize]
    if org_rows:
        df_org = pd.DataFrame(org_rows)
        csv_path = output_dir / f"{card_final}_organize_sem_match.csv"
        df_org.to_csv(csv_path, index=False, encoding="utf-8")
        logging.info(f"[CSV] Gerado: {csv_path}")

    if alter_rows:
        df_alt = pd.DataFrame(alter_rows)
        csv_path = output_dir / f"{card_final}_alterar.csv"
        df_alt.to_csv(csv_path, index=False, encoding="utf-8")
        logging.info(f"[CSV] Gerado: {csv_path}")

    # Matches - se houver, mas no código atual não há
    # Assumindo que matches seria result.matches, mas não existe
    # Para consistência, talvez deixar vazio ou não gerar


def generate_excel_report(
    reconciliation_results: Dict[str, ReconciliationResult],
    all_btg_txs: List[Transaction],          # mantido por compatibilidade
    all_organize_txs: List[Transaction],     # mantido por compatibilidade
    output_dir: str,
):
    """
    Gera Excel SOMENTE com diferenças (nunca inclui itens que bateram).
    Ordena por valor_brl (menor -> maior).
    Com fallback para CSV se Excel falhar.
    """
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    logging.info(f"[EXCEL] Iniciando geração de relatórios em: {out_dir}")

    total_files = 0

    for card_final, result in reconciliation_results.items():
        logging.info(f"[EXCEL] Processando cartão: {card_final}")

        btg_only_rows = result.missing_in_organize
        org_only_rows = result.extra_in_organize
        rows: list[dict] = []

        for pair in result.alterations:
            rows.append(_alter_to_row(pair))

        for tx in btg_only_rows:
            rows.append(_tx_to_row("INCLUIR", tx))

        for tx in org_only_rows:
            rows.append(_tx_to_row("EXCLUIR", tx))

        if not rows:
            continue

        df = pd.DataFrame(rows)

        # Ordenação pedida: menor para maior por valor
        df["valor_ord"] = df["valor_brl"].abs()  # ordena pelo "valor" independente do sinal
        df = df.sort_values(by=["valor_ord", "acao", "data"], ascending=[True, True, True]).drop(columns=["valor_ord"])

        report_path = out_dir / f"{card_final}_diferencas.xlsx"

        # Remover arquivo existente se houver
        if report_path.exists():
            logging.warning(f"[EXCEL] Removendo arquivo anterior: {report_path}")
            report_path.unlink()

        tmp_path = report_path.with_suffix(".tmp.xlsx")

        try:
            with pd.ExcelWriter(tmp_path, engine="xlsxwriter") as writer:
                df.to_excel(writer, sheet_name="diferencas", index=False)

                resumo = pd.DataFrame(
                    {
                        "campo": [
                            "cartao",
                            "qtd_alterar",
                            "qtd_incluir",
                            "qtd_excluir",
                        ],
                        "valor": [
                            card_final,
                            len(result.alterations),
                            len(btg_only_rows),
                            len(org_only_rows),
                        ],
                    }
                )
                resumo.to_excel(writer, sheet_name="resumo", index=False)

            tmp_path.replace(report_path)
            logging.info(f"[EXCEL] Gerado: {report_path}")
            total_files += 1

        except Exception:
            logging.exception(f"[EXCEL ERROR] Falha ao gerar relatório Excel: {report_path}")
            _generate_csv_fallback(card_final, result, out_dir)
            if tmp_path.exists():
                tmp_path.unlink()

    # logging.info(f"Relatórios gerados: {total_files}")  # Removido temporariamente para diagnóstico
