"""
Cálculo de IPI, PIS e COFINS (Regime Cumulativo, Não Cumulativo e Simples Nacional).
"""

from decimal import Decimal
from .resolver import RegraFiscalItem, q2, q4

CSTS_IPI_TRIBUTADO = {'00', '49', '50', '99'}
CSTS_PIS_COFINS_ALIQ = {'01', '02'}
CSTS_PIS_COFINS_NT = {'04', '05', '06', '07', '08', '09'}


def calcular_ipi_item(
    valor_prod: Decimal,
    valor_frete: Decimal,
    valor_seguro: Decimal,
    valor_outras: Decimal,
    regra: RegraFiscalItem,
) -> dict:
    cst = (regra.cst_ipi or '').strip()
    if not cst:
        return {
            'cst_ipi': '',
            'c_enq_ipi': regra.c_enq_ipi or '999',
            'base_calculo_ipi': Decimal('0.00'),
            'aliquota_ipi': Decimal('0.00'),
            'valor_ipi': Decimal('0.00'),
        }

    bc_ipi = Decimal('0.00')
    v_ipi = Decimal('0.00')
    aliq = q2(regra.aliquota_ipi)
    if cst in CSTS_IPI_TRIBUTADO and aliq > 0:
        bc_ipi = max(Decimal('0.00'), q2(valor_prod + valor_frete + valor_seguro + valor_outras))
        v_ipi = q2(bc_ipi * aliq / Decimal('100'))

    return {
        'cst_ipi': cst,
        'c_enq_ipi': regra.c_enq_ipi or '999',
        'base_calculo_ipi': bc_ipi,
        'aliquota_ipi': aliq,
        'valor_ipi': v_ipi,
    }


def calcular_pis_cofins_item(
    valor_prod: Decimal,
    valor_frete: Decimal,
    valor_seguro: Decimal,
    valor_outras: Decimal,
    valor_desconto: Decimal,
    valor_icms: Decimal,
    crt: int,
    regra: RegraFiscalItem,
    excluir_icms_bc: bool = True,
) -> dict:
    """
    Calcula PIS e COFINS. Aplica exclusão do ICMS da BC (STF Tema 69) quando Regime Normal.
    """
    bc_base = valor_prod + valor_frete + valor_seguro + valor_outras - valor_desconto
    if excluir_icms_bc and crt == 3 and valor_icms > 0:
        bc_base -= valor_icms
    bc_base = max(Decimal('0.00'), q2(bc_base))

    def _calc(cst: str, aliq: Decimal):
        cst = (cst or '49').strip()
        aliq = q4(aliq)
        if cst in CSTS_PIS_COFINS_NT:
            return cst, Decimal('0.00'), Decimal('0.0000'), Decimal('0.00')
        if cst in CSTS_PIS_COFINS_ALIQ:
            v = q2(bc_base * aliq / Decimal('100'))
            return cst, bc_base, aliq, v
        # Outras operações (49, 50..99): se houver alíquota > 0, tributa; senão BC=0, aliq=0, v=0
        if aliq > 0:
            v = q2(bc_base * aliq / Decimal('100'))
            return cst, bc_base, aliq, v
        return cst, Decimal('0.00'), Decimal('0.0000'), Decimal('0.00')

    cst_p, bc_p, aliq_p, v_p = _calc(regra.cst_pis, regra.aliquota_pis)
    cst_c, bc_c, aliq_c, v_c = _calc(regra.cst_cofins, regra.aliquota_cofins)

    return {
        'cst_pis': cst_p,
        'base_calculo_pis': bc_p,
        'aliquota_pis': aliq_p,
        'valor_pis': v_p,
        'cst_cofins': cst_c,
        'base_calculo_cofins': bc_c,
        'aliquota_cofins': aliq_c,
        'valor_cofins': v_c,
    }
