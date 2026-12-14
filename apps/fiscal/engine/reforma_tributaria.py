"""
Motor de Cálculo da Reforma Tributária do Consumo (EC 132/2023, LC 214/2025 e NT 2025.002).
Calcula IBS (UF + Município), CBS (Federal) e Imposto Seletivo (IS) por item.
"""

from datetime import date
from decimal import Decimal

from .resolver import RegraFiscalItem, q2, q4

# CSTs da tabela NT 2025.002 que não possuem grupo gIBSCBS (isentos, imunes, suspensos)
CSTS_RTC_SEM_CALCULO = {'400', '410', '550'}


def buscar_aliquotas_rtc(ano: int, uf_destino: str = '', cmun_destino: str = '') -> tuple[Decimal, Decimal, Decimal]:
    """
    Busca (pCBS, pIBSUF, pIBSMun) em TabelaAliquotaRTC com cascata:
    1) (ano, uf, municipio)  2) (ano, uf, '')  3) (ano, '', '')  4) fallback legal 2026 (0.90 / 0.10 / 0.00).
    """
    from apps.fiscal.models import TabelaAliquotaRTC

    uf = (uf_destino or '').upper()
    cmun = (cmun_destino or '').strip()

    for filtro in (
        {'ano_vigencia': ano, 'uf': uf, 'codigo_ibge_municipio': cmun},
        {'ano_vigencia': ano, 'uf': uf, 'codigo_ibge_municipio': ''},
        {'ano_vigencia': ano, 'uf': '', 'codigo_ibge_municipio': ''},
    ):
        if filtro['codigo_ibge_municipio'] and not cmun:
            continue
        if filtro['uf'] and not uf:
            continue
        row = TabelaAliquotaRTC.objects.filter(ativo=True, **filtro).first()
        if row:
            return q4(row.aliquota_cbs), q4(row.aliquota_ibs_uf), q4(row.aliquota_ibs_mun)

    # Fallback legal 2026 (LC 214/2025 art. 343 — ano-teste)
    return Decimal('0.9000'), Decimal('0.1000'), Decimal('0.0000')


def buscar_classificacao_rtc(c_class_trib: str):
    from apps.fiscal.models import ClassificacaoTributariaRTC

    if not c_class_trib:
        return None
    return ClassificacaoTributariaRTC.objects.filter(c_class_trib=c_class_trib, ativo=True).first()


def calcular_reforma_tributaria_item(
    valor_prod: Decimal,
    valor_frete: Decimal,
    valor_seguro: Decimal,
    valor_outras: Decimal,
    valor_desconto: Decimal,
    valor_icms: Decimal,
    valor_pis: Decimal,
    valor_cofins: Decimal,
    uf_destino: str,
    cmun_destino: str,
    regra: RegraFiscalItem,
    habilitado: bool = True,
    ano_referencia: int | None = None,
) -> dict:
    """
    Calcula IBS UF, IBS Mun, CBS e Imposto Seletivo (IS) de acordo com LC 214/2025 e NT 2025.002.
    A base de cálculo (vBC) exclui ICMS, PIS e COFINS destacados na operação (cálculo "por fora").
    """
    vazio = {
        'cst_ibs_cbs': '',
        'c_class_trib': '',
        'base_calculo_ibs_cbs': Decimal('0.00'),
        'aliquota_ibs_uf': Decimal('0.0000'),
        'reducao_ibs_uf': Decimal('0.0000'),
        'valor_ibs_uf': Decimal('0.00'),
        'aliquota_ibs_mun': Decimal('0.0000'),
        'reducao_ibs_mun': Decimal('0.0000'),
        'valor_ibs_mun': Decimal('0.00'),
        'valor_ibs': Decimal('0.00'),
        'aliquota_cbs': Decimal('0.0000'),
        'reducao_cbs': Decimal('0.0000'),
        'valor_cbs': Decimal('0.00'),
        'cst_is': '',
        'c_class_trib_is': '',
        'base_calculo_is': Decimal('0.00'),
        'aliquota_is': Decimal('0.0000'),
        'valor_is': Decimal('0.00'),
    }
    if not habilitado:
        return vazio

    ano = ano_referencia or date.today().year
    cst = (regra.cst_ibs_cbs or '000').zfill(3)
    c_class = (regra.c_class_trib or '000001').zfill(6)

    cls = buscar_classificacao_rtc(c_class)
    p_red_ibs = q4(cls.p_red_ibs) if cls else Decimal('0.0000')
    p_red_cbs = q4(cls.p_red_cbs) if cls else Decimal('0.0000')
    ind_tributado = cls.ind_tributado if cls else (cst not in CSTS_RTC_SEM_CALCULO)

    # Base de cálculo por fora: exclui ICMS, PIS e COFINS
    v_bc_base = valor_prod + valor_frete + valor_seguro + valor_outras - valor_desconto - valor_icms - valor_pis - valor_cofins
    v_bc_base = max(Decimal('0.00'), q2(v_bc_base))

    # Imposto Seletivo (IS) integra a base de cálculo de IBS e CBS (LC 214/2025 art. 12 §1º)
    cst_is = (regra.cst_is or '').strip()
    c_class_is = (regra.c_class_trib_is or '').strip()
    p_is = q4(regra.aliquota_is)
    bc_is = Decimal('0.00')
    v_is = Decimal('0.00')
    if cst_is and c_class_is and p_is > 0:
        bc_is = v_bc_base
        v_is = q2(bc_is * p_is / Decimal('100'))

    res = dict(vazio)
    res['cst_ibs_cbs'] = cst
    res['c_class_trib'] = c_class
    res['cst_is'] = cst_is
    res['c_class_trib_is'] = c_class_is
    res['base_calculo_is'] = bc_is
    res['aliquota_is'] = p_is
    res['valor_is'] = v_is

    if not ind_tributado or cst in CSTS_RTC_SEM_CALCULO:
        return res

    p_cbs, p_ibs_uf, p_ibs_mun = buscar_aliquotas_rtc(ano, uf_destino, cmun_destino)
    bc_ibs_cbs = q2(v_bc_base + v_is)

    p_ibs_uf_efet = q4(p_ibs_uf * (Decimal('100') - p_red_ibs) / Decimal('100'))
    p_ibs_mun_efet = q4(p_ibs_mun * (Decimal('100') - p_red_ibs) / Decimal('100'))
    p_cbs_efet = q4(p_cbs * (Decimal('100') - p_red_cbs) / Decimal('100'))

    v_ibs_uf = q2(bc_ibs_cbs * p_ibs_uf_efet / Decimal('100'))
    v_ibs_mun = q2(bc_ibs_cbs * p_ibs_mun_efet / Decimal('100'))
    v_ibs = q2(v_ibs_uf + v_ibs_mun)
    v_cbs = q2(bc_ibs_cbs * p_cbs_efet / Decimal('100'))

    res.update({
        'base_calculo_ibs_cbs': bc_ibs_cbs,
        'aliquota_ibs_uf': p_ibs_uf,
        'reducao_ibs_uf': p_red_ibs,
        'valor_ibs_uf': v_ibs_uf,
        'aliquota_ibs_mun': p_ibs_mun,
        'reducao_ibs_mun': p_red_ibs,
        'valor_ibs_mun': v_ibs_mun,
        'valor_ibs': v_ibs,
        'aliquota_cbs': p_cbs,
        'reducao_cbs': p_red_cbs,
        'valor_cbs': v_cbs,
    })
    return res
