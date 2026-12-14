"""
Resolução de regras fiscais por operação (Empresa CRT/Regime + DivisaoImpostosSaida + Produto + Destinatário + UF).
"""

from dataclasses import dataclass
from decimal import Decimal

SUL_SUDESTE_EXCETO_ES = {'PR', 'SC', 'RS', 'SP', 'RJ', 'MG'}
ALIQUOTA_INTERNA_PADRAO_UF = {
    'PR': Decimal('19.50'),
    'SP': Decimal('18.00'),
    'SC': Decimal('17.00'),
    'RS': Decimal('17.00'),
    'MG': Decimal('18.00'),
    'RJ': Decimal('20.00'),
    'BA': Decimal('20.50'),
    'GO': Decimal('19.00'),
    'MT': Decimal('17.00'),
    'MS': Decimal('17.00'),
    'DF': Decimal('20.00'),
    'ES': Decimal('17.00'),
}


def q2(valor) -> Decimal:
    return Decimal(str(valor or 0)).quantize(Decimal('0.01'))


def q4(valor) -> Decimal:
    return Decimal(str(valor or 0)).quantize(Decimal('0.0001'))


def obter_uf_pessoa(pessoa) -> str:
    if not pessoa:
        return ''
    try:
        rel = getattr(pessoa, 'endereco_principal_rel', None)
        end = rel.endereco if rel else pessoa.enderecos.first()
        if end and end.cidade and end.cidade.estado:
            return (end.cidade.estado.uf or '').upper()
    except Exception:
        pass
    return ''


def obter_cmun_pessoa(pessoa) -> str:
    if not pessoa:
        return ''
    try:
        rel = getattr(pessoa, 'endereco_principal_rel', None)
        end = rel.endereco if rel else pessoa.enderecos.first()
        if end and end.cidade:
            return str(end.cidade.codigo_ibge).zfill(7)
    except Exception:
        pass
    return ''


def determinar_id_dest(uf_emit: str, uf_dest: str, modelo: str = '55', is_exterior: bool = False) -> int:
    if str(modelo) == '65':
        return 1
    if is_exterior or (uf_dest or '').upper() == 'EX':
        return 3
    if not uf_dest or (uf_emit or '').upper() == (uf_dest or '').upper():
        return 1
    return 2


def determinar_ind_ie_dest(destinatario, modelo: str = '55') -> str:
    if str(modelo) == '65' or destinatario is None:
        return '9'
    ind = str(getattr(destinatario, 'indicador_ie', '') or '').strip()
    ie = ''.join(filter(str.isdigit, str(getattr(destinatario, 'rg_ie', '') or '')))
    if ind == '1' and ie:
        return '1'
    if ind == '2' or getattr(destinatario, 'isento_ie', False):
        return '2'
    if ie and not destinatario.is_pf():
        return '1'
    return '9'


def obter_aliquota_interestadual(uf_origem: str, uf_destino: str, origem_mercadoria: str = '0') -> Decimal:
    uf_o = (uf_origem or 'PR').upper()
    uf_d = (uf_destino or uf_o).upper()
    if uf_o == uf_d:
        return ALIQUOTA_INTERNA_PADRAO_UF.get(uf_o, Decimal('18.00'))
    if str(origem_mercadoria) in ('1', '2', '3', '8'):
        return Decimal('4.00')
    if uf_o in SUL_SUDESTE_EXCETO_ES and uf_d not in SUL_SUDESTE_EXCETO_ES:
        return Decimal('7.00')
    return Decimal('12.00')


@dataclass
class RegraFiscalItem:
    cfop: str = '5102'
    origem: str = '0'
    cst_icms: str = ''
    csosn: str = ''
    modalidade_bc_icms: int = 3
    aliquota_icms: Decimal = Decimal('0')
    reducao_bc_icms: Decimal = Decimal('0')
    aliquota_credito_sn: Decimal = Decimal('0')
    modalidade_bc_icms_st: int = 4
    aliquota_mva: Decimal = Decimal('0')
    aliquota_icms_st: Decimal = Decimal('0')
    reducao_bc_icms_st: Decimal = Decimal('0')
    aliquota_fcp: Decimal = Decimal('0')
    aliquota_fcp_st: Decimal = Decimal('0')
    aliquota_icms_uf_dest: Decimal = Decimal('0')
    aliquota_fcp_uf_dest: Decimal = Decimal('0')
    c_benef: str = ''
    cst_pis: str = '49'
    aliquota_pis: Decimal = Decimal('0')
    cst_cofins: str = '49'
    aliquota_cofins: Decimal = Decimal('0')
    cst_ipi: str = ''
    c_enq_ipi: str = '999'
    aliquota_ipi: Decimal = Decimal('0')
    cst_ibs_cbs: str = '000'
    c_class_trib: str = '000001'
    cst_is: str = ''
    c_class_trib_is: str = ''
    aliquota_is: Decimal = Decimal('0')
    somar_frete_bc_icms: bool = True
    somar_seguro_bc_icms: bool = True
    somar_outras_bc_icms: bool = True
    somar_frete_bc_icms_st: bool = True
    somar_seguro_bc_icms_st: bool = True
    somar_outras_bc_icms_st: bool = True
    somar_ipi_bc_icms_st: bool = False


def resolver_regra_item(
    empresa,
    produto,
    destinatario=None,
    modelo: str = '55',
    id_dest: int = 1,
    cfop_override: str = '',
) -> RegraFiscalItem:
    """
    Resolve a tributação efetiva de um item combinando:
    1) Perfil fiscal (DivisaoImpostosSaida do produto ou padrão da empresa)
    2) Campos fiscais explícitos do Produto
    3) Defaults do regime tributário da Empresa (CRT 1/2/4 = SN; CRT 3 = LP/LR)
    """
    crt = empresa.crt_nfe or 1
    is_sn = crt in (1, 2, 4)
    regime_fed = empresa.regime_tributacao_federal or 0  # 0=SN, 1=LP, 2=LR
    uf_emit = (empresa.uf_web_service_nfe or 'PR').upper()
    uf_dest = obter_uf_pessoa(destinatario) or uf_emit
    ind_ie_dest = determinar_ind_ie_dest(destinatario, modelo=modelo)

    div = getattr(produto, 'divisao_impostos_saida', None) or getattr(empresa, 'divisao_impostos_saida_padrao', None)

    # 1. CFOP
    cfop = (cfop_override or '').strip()
    if not cfop:
        if id_dest == 3 and div and div.cfop_fora_pais_id:
            cfop = div.cfop_fora_pais_id
        elif id_dest == 2:
            if ind_ie_dest == '1' and div and div.cfop_fora_estado_contribuinte_id:
                cfop = div.cfop_fora_estado_contribuinte_id
            elif ind_ie_dest != '1' and div and div.cfop_fora_estado_nao_contribuinte_id:
                cfop = div.cfop_fora_estado_nao_contribuinte_id
            elif div and div.cfop_fora_estado_id:
                cfop = div.cfop_fora_estado_id
            elif getattr(produto, 'cfop_venda_interestadual', ''):
                cfop = produto.cfop_venda_interestadual
            else:
                cfop = '6102'
        else:
            if div and div.cfop_dentro_estado_id:
                cfop = div.cfop_dentro_estado_id
            elif getattr(produto, 'cfop_venda_estadual', ''):
                cfop = produto.cfop_venda_estadual
            else:
                cfop = '5102'

    # Garante prefixo 5 para NFC-e (operação interna presencial/consumidor)
    if str(modelo) == '65' and cfop and not cfop.startswith('5'):
        cfop = '5' + cfop[1:]

    # 2. Origem
    origem = str(getattr(produto, 'origem', '0') or '0')[:1]

    # 3. ICMS / CSOSN
    prod_cst = (getattr(produto, 'cst_icms', '') or '').strip()
    div_cst = (div.cst_icms.cst if div and div.cst_icms_id else '').strip()
    div_csosn = (getattr(div, 'csosn', '') or '').strip() if div else ''

    cst_icms = ''
    csosn = ''
    if is_sn:
        # Se o produto tem CSOSN de 3 dígitos (101..900), usa; senão divisão; senão 102
        if len(prod_cst) == 3 and prod_cst[0] in ('1', '2', '3', '4', '5', '9'):
            csosn = prod_cst
        elif div_csosn:
            csosn = div_csosn
        elif len(div_cst) == 3:
            csosn = div_cst
        else:
            csosn = '500' if cfop.endswith('405') else '102'
    else:
        if len(prod_cst) == 2:
            cst_icms = prod_cst
        elif len(div_cst) == 2:
            cst_icms = div_cst
        else:
            cst_icms = '60' if cfop.endswith('405') else '00'

    aliq_icms = Decimal(str(getattr(produto, 'aliquota_icms', 0) or 0))
    if aliq_icms == 0 and div and div.aliquota_icms:
        aliq_icms = Decimal(str(div.aliquota_icms))
    if not is_sn and aliq_icms == 0 and cst_icms in ('00', '10', '20', '70', '90'):
        aliq_icms = obter_aliquota_interestadual(uf_emit, uf_dest, origem)
    elif not is_sn and id_dest == 2 and cst_icms in ('00', '10', '20', '70', '90'):
        # Em operação interestadual, respeita alíquota interestadual legal (4%, 7% ou 12%)
        aliq_icms = obter_aliquota_interestadual(uf_emit, uf_dest, origem)

    red_bc = Decimal(str(getattr(produto, 'reducao_bc_icms', 0) or 0))
    if red_bc == 0 and div:
        red_bc = Decimal(str(div.reducao_bc_icms or div.percentual_reducao_base_calculo_icms or 0))

    mod_bc = getattr(produto, 'modalidade_bc_icms', None)
    if mod_bc is None and div:
        mod_bc = div.modalidade_bc_icms
    mod_bc = 3 if mod_bc is None else int(mod_bc)

    # ST e FCP
    mva = Decimal(str(getattr(produto, 'aliquota_mva', 0) or 0)) or (Decimal(str(div.aliquota_mva)) if div else Decimal('0'))
    aliq_st = Decimal(str(getattr(produto, 'aliquota_icms_st', 0) or 0)) or (Decimal(str(div.aliquota_icms_st)) if div else Decimal('0'))
    red_st = Decimal(str(getattr(produto, 'reducao_bc_icms_st', 0) or 0)) or (Decimal(str(div.reducao_bc_icms_st)) if div else Decimal('0'))
    mod_bc_st = int(div.modalidade_bc_icms_st) if div and div.modalidade_bc_icms_st is not None else 4

    aliq_fcp = Decimal(str(getattr(produto, 'aliquota_fcp', 0) or 0)) or (Decimal(str(getattr(div, 'aliquota_fcp', 0) or 0)) if div else Decimal('0'))
    c_benef = (getattr(produto, 'c_benef', '') or '').strip() or (getattr(div, 'c_benef', '') or '').strip()

    # Alíquota interna UF destino para DIFAL
    aliq_uf_dest = ALIQUOTA_INTERNA_PADRAO_UF.get(uf_dest, Decimal('18.00'))

    # 4. PIS / COFINS
    cst_pis = (getattr(produto, 'cst_pis', '') or '').strip() or (div.cst_pis.cst if div and div.cst_pis_id else '')
    aliq_pis = Decimal(str(getattr(produto, 'aliquota_pis', 0) or 0)) or (Decimal(str(div.aliquota_pis)) if div else Decimal('0'))
    cst_cofins = (getattr(produto, 'cst_cofins', '') or '').strip() or (div.cst_cofins.cst if div and div.cst_cofins_id else '')
    aliq_cofins = Decimal(str(getattr(produto, 'aliquota_cofins', 0) or 0)) or (Decimal(str(div.aliquota_cofins)) if div else Decimal('0'))

    if not cst_pis:
        if is_sn or regime_fed == 0:
            cst_pis, aliq_pis = '49', Decimal('0')
        elif regime_fed == 1:  # Lucro Presumido (cumulativo)
            cst_pis, aliq_pis = '01', Decimal('0.6500')
        else:  # Lucro Real (não cumulativo)
            cst_pis, aliq_pis = '01', Decimal('1.6500')

    if not cst_cofins:
        if is_sn or regime_fed == 0:
            cst_cofins, aliq_cofins = '49', Decimal('0')
        elif regime_fed == 1:
            cst_cofins, aliq_cofins = '01', Decimal('3.0000')
        else:
            cst_cofins, aliq_cofins = '01', Decimal('7.6000')

    # 5. IPI
    cst_ipi = (getattr(produto, 'cst_ipi', '') or '').strip() or (div.cst_ipi.cst if div and div.cst_ipi_id else '')
    c_enq_ipi = (getattr(produto, 'c_enq_ipi', '') or '').strip() or (getattr(div, 'c_enq_ipi', '') or '999').strip()
    aliq_ipi = Decimal(str(getattr(produto, 'aliquota_ipi', 0) or 0)) or (Decimal(str(div.aliquota_ipi)) if div else Decimal('0'))

    # 6. Reforma Tributária (IBS/CBS/IS)
    cst_ibs_cbs = (getattr(produto, 'cst_ibs_cbs', '') or '').strip() or (getattr(div, 'cst_ibs_cbs', '') or '').strip() or '000'
    c_class_trib = (getattr(produto, 'c_class_trib', '') or '').strip() or (getattr(div, 'c_class_trib', '') or '').strip() or '000001'
    cst_is = (getattr(produto, 'cst_is', '') or '').strip()
    c_class_trib_is = (getattr(produto, 'c_class_trib_is', '') or '').strip()
    aliq_is = Decimal(str(getattr(produto, 'aliquota_is', 0) or 0))

    return RegraFiscalItem(
        cfop=cfop,
        origem=origem,
        cst_icms=cst_icms,
        csosn=csosn,
        modalidade_bc_icms=mod_bc,
        aliquota_icms=aliq_icms,
        reducao_bc_icms=red_bc,
        aliquota_credito_sn=Decimal(str(getattr(empresa, 'aliquota_credito_sn', 0) or 0)),
        modalidade_bc_icms_st=mod_bc_st,
        aliquota_mva=mva,
        aliquota_icms_st=aliq_st,
        reducao_bc_icms_st=red_st,
        aliquota_fcp=aliq_fcp,
        aliquota_icms_uf_dest=aliq_uf_dest,
        c_benef=c_benef,
        cst_pis=cst_pis,
        aliquota_pis=aliq_pis,
        cst_cofins=cst_cofins,
        aliquota_cofins=aliq_cofins,
        cst_ipi=cst_ipi,
        c_enq_ipi=c_enq_ipi,
        aliquota_ipi=aliq_ipi,
        cst_ibs_cbs=cst_ibs_cbs,
        c_class_trib=c_class_trib,
        cst_is=cst_is,
        c_class_trib_is=c_class_trib_is,
        aliquota_is=aliq_is,
        somar_frete_bc_icms=div.somar_frete_bc_icms if div else True,
        somar_seguro_bc_icms=div.somar_seguro_bc_icms if div else True,
        somar_outras_bc_icms=div.somar_outras_desp_bc_icms if div else True,
        somar_frete_bc_icms_st=div.somar_frete_bc_icms_st if div else True,
        somar_seguro_bc_icms_st=div.somar_seguro_bc_icms_st if div else True,
        somar_outras_bc_icms_st=div.somar_outras_desp_bc_icms_st if div else True,
        somar_ipi_bc_icms_st=div.somar_ipi_bc_icms_st if div else False,
    )
