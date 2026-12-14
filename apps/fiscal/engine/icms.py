"""
Cálculo de ICMS (Simples Nacional CSOSN 101..900 e Regime Normal CST 00..90),
ICMS-ST, Redução de BC, FCP, FCP-ST, Desoneração e DIFAL (EC 87/2015).
"""

from decimal import Decimal
from .resolver import RegraFiscalItem, q2


def calcular_icms_item(
    valor_prod: Decimal,
    valor_frete: Decimal,
    valor_seguro: Decimal,
    valor_outras: Decimal,
    valor_desconto: Decimal,
    valor_ipi: Decimal,
    crt: int,
    id_dest: int,
    consumo_final: bool,
    ind_ie_dest: str,
    regra: RegraFiscalItem,
) -> dict:
    """Calcula todos os valores de ICMS, ST, FCP e DIFAL de um item."""
    is_sn = crt in (1, 2, 4)

    # Base bruta ICMS próprio
    bc_bruta = valor_prod - valor_desconto
    if regra.somar_frete_bc_icms:
        bc_bruta += valor_frete
    if regra.somar_seguro_bc_icms:
        bc_bruta += valor_seguro
    if regra.somar_outras_bc_icms:
        bc_bruta += valor_outras
    if consumo_final and ind_ie_dest == '9':
        # Na venda para consumidor final não contribuinte, IPI integra BC do ICMS (CF art. 155 §2º XI)
        bc_bruta += valor_ipi
    bc_bruta = max(Decimal('0.00'), q2(bc_bruta))

    res = {
        'cst_icms': '' if is_sn else (regra.cst_icms or '00'),
        'csosn': (regra.csosn or '102') if is_sn else '',
        'modalidade_bc_icms': regra.modalidade_bc_icms,
        'reducao_bc_icms': q2(regra.reducao_bc_icms),
        'base_calculo_icms': Decimal('0.00'),
        'aliquota_icms': q2(regra.aliquota_icms),
        'valor_icms': Decimal('0.00'),
        'aliquota_credito_sn': Decimal('0.00'),
        'valor_credito_sn': Decimal('0.00'),
        'modalidade_bc_icms_st': regra.modalidade_bc_icms_st,
        'aliquota_mva': q2(regra.aliquota_mva),
        'reducao_bc_icms_st': q2(regra.reducao_bc_icms_st),
        'base_calculo_icms_st': Decimal('0.00'),
        'aliquota_icms_st': q2(regra.aliquota_icms_st),
        'valor_icms_st': Decimal('0.00'),
        'base_calculo_fcp': Decimal('0.00'),
        'aliquota_fcp': q2(regra.aliquota_fcp),
        'valor_fcp': Decimal('0.00'),
        'base_calculo_fcp_st': Decimal('0.00'),
        'aliquota_fcp_st': q2(regra.aliquota_fcp_st),
        'valor_fcp_st': Decimal('0.00'),
        'valor_icms_deson': Decimal('0.00'),
        'motivo_desoneracao': '',
        'base_calculo_uf_dest': Decimal('0.00'),
        'aliquota_fcp_uf_dest': Decimal('0.00'),
        'aliquota_icms_uf_dest': Decimal('0.00'),
        'aliquota_icms_inter': Decimal('0.00'),
        'valor_fcp_uf_dest': Decimal('0.00'),
        'valor_icms_uf_dest': Decimal('0.00'),
        'valor_icms_uf_remet': Decimal('0.00'),
    }

    if is_sn:
        csosn = res['csosn']
        if csosn in ('101', '201') and regra.aliquota_credito_sn > 0:
            res['aliquota_credito_sn'] = q2(regra.aliquota_credito_sn)
            res['valor_credito_sn'] = q2(bc_bruta * regra.aliquota_credito_sn / Decimal('100'))

        if csosn in ('201', '202', '203', '900') and regra.aliquota_icms_st > 0:
            _calcular_st(
                res, valor_prod, valor_frete, valor_seguro, valor_outras,
                valor_desconto, valor_ipi, bc_bruta, regra, is_sn=True,
            )

        if csosn == '900' and regra.aliquota_icms > 0:
            bc = _aplicar_reducao(bc_bruta, regra.reducao_bc_icms)
            res['base_calculo_icms'] = bc
            res['valor_icms'] = q2(bc * regra.aliquota_icms / Decimal('100'))

        return res

    # ---- Regime Normal (CRT 3) ----
    cst = res['cst_icms']
    if cst in ('00', '10', '20', '51', '70', '90'):
        bc = _aplicar_reducao(bc_bruta, regra.reducao_bc_icms) if cst in ('20', '51', '70', '90') else bc_bruta
        res['base_calculo_icms'] = bc
        res['valor_icms'] = q2(bc * regra.aliquota_icms / Decimal('100'))
        if regra.aliquota_fcp > 0 and bc > 0:
            res['base_calculo_fcp'] = bc
            res['valor_fcp'] = q2(bc * regra.aliquota_fcp / Decimal('100'))

    if cst in ('10', '30', '70', '90') and regra.aliquota_icms_st > 0:
        _calcular_st(
            res, valor_prod, valor_frete, valor_seguro, valor_outras,
            valor_desconto, valor_ipi, bc_bruta, regra, is_sn=False,
        )

    # DIFAL (EC 87/2015): Operação interestadual (idDest=2) para consumidor final não contribuinte (indIEDest=9)
    if id_dest == 2 and consumo_final and ind_ie_dest == '9' and cst in ('00', '20', '90'):
        aliq_dest = regra.aliquota_icms_uf_dest
        aliq_inter = regra.aliquota_icms
        if aliq_dest > aliq_inter and res['base_calculo_icms'] > 0:
            bc_difal = res['base_calculo_icms']
            dif_aliq = aliq_dest - aliq_inter
            v_difal = q2(bc_difal * dif_aliq / Decimal('100'))
            res['base_calculo_uf_dest'] = bc_difal
            res['aliquota_icms_uf_dest'] = q2(aliq_dest)
            res['aliquota_icms_inter'] = q2(aliq_inter)
            res['valor_icms_uf_dest'] = v_difal  # 100% UF destino desde 2019
            res['valor_icms_uf_remet'] = Decimal('0.00')
            if regra.aliquota_fcp_uf_dest > 0:
                res['aliquota_fcp_uf_dest'] = q2(regra.aliquota_fcp_uf_dest)
                res['valor_fcp_uf_dest'] = q2(bc_difal * regra.aliquota_fcp_uf_dest / Decimal('100'))

    return res


def _aplicar_reducao(base: Decimal, p_red: Decimal) -> Decimal:
    if p_red and p_red > 0:
        return q2(base * (Decimal('100') - p_red) / Decimal('100'))
    return q2(base)


def _calcular_st(
    res: dict,
    valor_prod: Decimal,
    valor_frete: Decimal,
    valor_seguro: Decimal,
    valor_outras: Decimal,
    valor_desconto: Decimal,
    valor_ipi: Decimal,
    bc_proprio_ref: Decimal,
    regra: RegraFiscalItem,
    is_sn: bool,
):
    base_st = valor_prod - valor_desconto
    if regra.somar_frete_bc_icms_st:
        base_st += valor_frete
    if regra.somar_seguro_bc_icms_st:
        base_st += valor_seguro
    if regra.somar_outras_bc_icms_st:
        base_st += valor_outras
    if regra.somar_ipi_bc_icms_st:
        base_st += valor_ipi

    base_st = max(Decimal('0.00'), base_st)
    bc_st = q2(base_st * (Decimal('1') + regra.aliquota_mva / Decimal('100')))
    if regra.reducao_bc_icms_st > 0:
        bc_st = _aplicar_reducao(bc_st, regra.reducao_bc_icms_st)

    icms_proprio = res['valor_icms']
    if is_sn and icms_proprio == 0 and regra.aliquota_icms > 0:
        icms_proprio = q2(bc_proprio_ref * regra.aliquota_icms / Decimal('100'))

    v_st = max(Decimal('0.00'), q2(bc_st * regra.aliquota_icms_st / Decimal('100') - icms_proprio))
    res['base_calculo_icms_st'] = bc_st
    res['valor_icms_st'] = v_st

    if regra.aliquota_fcp_st > 0 and bc_st > 0:
        res['base_calculo_fcp_st'] = bc_st
        res['valor_fcp_st'] = q2(bc_st * regra.aliquota_fcp_st / Decimal('100'))
