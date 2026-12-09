# concilia_pdfs/core/reconciliation.py
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from typing import List, Dict
import logging

from rapidfuzz import fuzz
from pydantic import BaseModel, Field

from concilia_pdfs.core.models import Transaction
from concilia_pdfs.utils.normalization import has_context_match, has_distinctive_shared_token

SIMILARITY_THRESHOLD = 70  # só para desempate
# Pares missing(BTG)+extra(ORG) com mesma data e descrição parecida viram um ALTERAR
ALTER_PAIR_SIMILARITY = 0.78
Q = Decimal("0.01")


def _q(x: Decimal) -> Decimal:
    return x.quantize(Q)


def amount_equal(a: Decimal, b: Decimal, tol: Decimal = Q) -> bool:
    return abs(a - b) <= tol


def similarity(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    return fuzz.ratio(a, b) / 100.0


def alteration_description_score(a: str, b: str) -> float:
    """Combina ratio + token_set_ratio para alinhar descrições com sufixos extras (ex.: 'medicamento')."""
    if not a or not b:
        return 0.0
    return max(
        fuzz.ratio(a, b) / 100.0,
        fuzz.token_set_ratio(a, b) / 100.0,
    )


def score_candidate(b: Transaction, c: Transaction) -> tuple[int, float]:
    days_diff = abs((b.tx_date - c.tx_date).days)
    sim_score = similarity(b.description_norm, c.description_norm)
    return (-days_diff, sim_score)


class AlterationPair(BaseModel):
    """Mesmo lançamento nas duas fontes, com valor divergente (ajuste em vez de excluir+incluir)."""

    btg: Transaction
    organize: Transaction


class ReconciliationResult(BaseModel):
    card_final: str
    missing_in_organize: List[Transaction] = Field(default_factory=list)  # INCLUIR
    extra_in_organize: List[Transaction] = Field(default_factory=list)    # EXCLUIR
    alterations: List[AlterationPair] = Field(default_factory=list)       # ALTERAR


def _same_sign_amount(a: Decimal, b: Decimal) -> bool:
    return (a >= 0 and b >= 0) or (a < 0 and b < 0)


def _is_alteration_candidate(btg: Transaction, org: Transaction) -> bool:
    if btg.tx_date != org.tx_date:
        return False
    if not _same_sign_amount(btg.amount, org.amount):
        return False
    # Comparar centavos quantizados: 141 e 141,01 são o mesmo lançamento com correção,
    # mas amount_equal(·,·, tol=1 centavo) os trata como iguais e impedia o ALTERAR.
    if _q(btg.amount) == _q(org.amount):
        return False
    if not has_context_match(btg.description_norm, org.description_norm):
        return False
    # Notion Fu8dto48... vs Notion ... dstudium: fuzzy baixo, mas token distintivo compartilhado
    if has_distinctive_shared_token(btg.description_norm, org.description_norm):
        return True
    if alteration_description_score(btg.description_norm, org.description_norm) < ALTER_PAIR_SIMILARITY:
        return False
    return True


def pair_alterations(
    missing_btg: List[Transaction],
    extra_org: List[Transaction],
) -> tuple[List[AlterationPair], List[Transaction], List[Transaction]]:
    """
    Une um lançamento só na BTG com um só no Organize (mesma data, descrição alinhada, valor diferente).
    Cada transação entra em no máximo um par (greedy pelo maior similarity).
    """
    scored: list[tuple[float, int, int]] = []
    for i, b in enumerate(missing_btg):
        for j, o in enumerate(extra_org):
            if _is_alteration_candidate(b, o):
                scored.append((alteration_description_score(b.description_norm, o.description_norm), i, j))
    scored.sort(key=lambda t: t[0], reverse=True)
    used_i: set[int] = set()
    used_j: set[int] = set()
    alterations: List[AlterationPair] = []
    for sim, i, j in scored:
        if i in used_i or j in used_j:
            continue
        used_i.add(i)
        used_j.add(j)
        pair = AlterationPair(btg=missing_btg[i], organize=extra_org[j])
        alterations.append(pair)
        logging.info(
            f"[ALTERAR] card={missing_btg[i].card_final} data={missing_btg[i].tx_date} "
            f"sim={sim:.2f} org={pair.organize.amount} -> btg={pair.btg.amount}"
        )
    remaining_btg = [missing_btg[i] for i in range(len(missing_btg)) if i not in used_i]
    remaining_org = [extra_org[j] for j in range(len(extra_org)) if j not in used_j]
    return alterations, remaining_btg, remaining_org


def reconcile_transactions(
    btg_txs: List[Transaction],
    org_txs: List[Transaction],
) -> Dict[str, ReconciliationResult]:
    """
    Match principal por VALOR, tolerante a inversão de sinal.
    Trata duplicados como multiconjunto, respeitando contagem.
    Garante que NÃO vai marcar INCLUIR se existir no Organize (mesmo valor),
    mesmo que o parser tenha invertido sinal diferente.
    """

    btg_by_card = defaultdict(list)
    org_by_card = defaultdict(list)

    for tx in btg_txs:
        btg_by_card[tx.card_final].append(tx)

    for tx in org_txs:
        org_by_card[tx.card_final].append(tx)

    results: Dict[str, ReconciliationResult] = {}

    for card_final in sorted(set(btg_by_card.keys()) | set(org_by_card.keys())):
        btg = btg_by_card.get(card_final, [])
        org = org_by_card.get(card_final, [])

        # Index do Organize por valor quantizado
        org_index = defaultdict(list)
        for o in org:
            org_index[_q(o.amount)].append(o)

        used_org_ids = set()
        missing_in_organize: List[Transaction] = []

        # Agrupar BTG por chave lógica: (description_norm, amount_quantized)
        btg_groups = defaultdict(list)
        for b in btg:
            key = (b.description_norm, _q(b.amount))
            btg_groups[key].append(b)

        # Para cada grupo BTG
        for key, btg_group in btg_groups.items():
            desc_norm, amt_q = key
            btg_count = len(btg_group)

            # Encontrar candidatos no ORG: mesmo valor quantizado e contexto match
            candidates = []
            for o in org_index.get(amt_q, []):
                if id(o) not in used_org_ids and has_context_match(desc_norm, o.description_norm):
                    candidates.append(o)

            # Se não encontrou, tentar valor invertido
            if not candidates:
                inv_amt_q = _q(-amt_q)
                for o in org_index.get(inv_amt_q, []):
                    if id(o) not in used_org_ids and has_context_match(desc_norm, o.description_norm):
                        candidates.append(o)

            # Se ainda não, tentar absoluto
            if not candidates:
                abs_amt_q = _q(abs(amt_q))
                pool = []
                pool.extend(org_index.get(abs_amt_q, []))
                pool.extend(org_index.get(_q(-abs_amt_q), []))
                for o in pool:
                    if id(o) not in used_org_ids and has_context_match(desc_norm, o.description_norm):
                        candidates.append(o)

            # Fuzzy fallback (raramente usado para grupos)
            if not candidates:
                fuzzy_candidates = [
                    o for o in org
                    if id(o) not in used_org_ids
                    and similarity(desc_norm, o.description_norm) > 0.8
                    and amount_equal(amt_q, o.amount)
                    and has_context_match(desc_norm, o.description_norm)
                ]
                if fuzzy_candidates:
                    logging.warning(
                        f"[FALLBACK GROUP MATCH] card={card_final} desc='{desc_norm}' amount={amt_q} btg_count={btg_count} "
                        f"candidates={len(fuzzy_candidates)}"
                    )
                    candidates = fuzzy_candidates

            if not candidates:
                logging.debug(
                    f"[NO CANDIDATES] card={card_final} desc='{desc_norm}' amount={amt_q} btg_count={btg_count} "
                    f"org_index_keys={[k for k in org_index.keys() if abs(k) == abs(amt_q)]}"
                )

            # Ordenar candidatos por score (usando o primeiro BTG como referência para score)
            if candidates:
                ref_b = btg_group[0]
                candidates = sorted(
                    candidates,
                    key=lambda c: score_candidate(ref_b, c),
                    reverse=True,
                )

            # Matching: casar min(btg_count, len(candidates))
            matched_count = min(btg_count, len(candidates))
            for i in range(matched_count):
                best = candidates[i]
                used_org_ids.add(id(best))
                logging.debug(
                    f"[GROUP MATCH] card={card_final} desc='{desc_norm}' amount={amt_q} "
                    f"btg_count={btg_count} org_count={len(candidates)} matched={matched_count} "
                    f"-> ORG date={best.tx_date} desc='{best.description_norm}'"
                )

            # Adicionar não casados aos missing
            for i in range(matched_count, btg_count):
                missing_in_organize.append(btg_group[i])

            # Log de diagnóstico para grupos
            org_count = len(candidates)
            logging.debug(
                f"[DUPLICATE GROUP] key=({card_final}, '{desc_norm}', {amt_q}) btg_count={btg_count} org_count={org_count} matched={matched_count}"
            )

        extra_in_organize = [o for o in org if id(o) not in used_org_ids]

        alterations, missing_in_organize, extra_in_organize = pair_alterations(
            missing_in_organize, extra_in_organize
        )

        results[card_final] = ReconciliationResult(
            card_final=card_final,
            missing_in_organize=missing_in_organize,
            extra_in_organize=extra_in_organize,
            alterations=alterations,
        )

    return results
