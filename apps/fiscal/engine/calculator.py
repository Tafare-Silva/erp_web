"""
Orquestrador de cálculo fiscal: rateio de despesas acessórias, cálculo por item e fechamento exato dos totais da NF-e/NFC-e.
"""

from decimal import Decimal
from .resolver import (
    RegraFiscalItem,
    determinar_id_dest,
    determinar_ind_ie_dest,
    obter_cmun_pessoa,
    obter_uf_pessoa,
    q2,
    resolver_regra_item,
)
from .icms import calcular_icms_item
from .pis_cofins_ipi import calcular_ipi_item, calcular_pis_cofins_item
from .reforma_tributaria import calcular_reforma_tributaria_item


def ratear_valores_acessorios(
    itens: list,
    frete_total: Decimal = Decimal('0.00'),
    seguro_total: Decimal = Decimal('0.00'),
    desconto_total: Decimal = Decimal('0.00'),
    outras_total: Decimal = Decimal('0.00'),
):
    """
    Rateia proporcionalmente frete, seguro, desconto e outras despesas pelos itens com base em valor_total,
    ajustando eventuais centavos de arredondamento no último item.
    """
    if not itens:
        return
    soma_prod = sum((q2(i.valor_total) for i in itens), Decimal('0.00'))
    if soma_prod <= 0:
        return

    for campo_item, total_alvo in [
        ('valor_frete', q2(frete_total)),
        ('valor_seguro', q2(seguro_total)),
        ('valor_desconto', q2(desconto_total)),
        ('valor_outras', q2(outras_total)),
    ]:
        if total_alvo <= 0:
            continue
        ja_alocado = sum((q2(getattr(i, campo_item, 0)) for i in itens), Decimal('0.00'))
        if ja_alocado == total_alvo:
            continue
        acumulado = Decimal('0.00')
        for idx, item in enumerate(itens):
            if idx == len(itens) - 1:
                parcela = max(Decimal('0.00'), q2(total_alvo - acumulado))
            else:
                parcela = q2(total_alvo * (q2(item.valor_total) / soma_prod))
                acumulado += parcela
            setattr(item, campo_item, parcela)


def calcular_item_tributos(nfe, item, regra: RegraFiscalItem | None = None, ano_referencia: int | None = None):
    """
    Calcula e atribui todos os tributos (IPI, ICMS/CSOSN/ST/FCP/DIFAL, PIS, COFINS e IBS/CBS/IS) em um NFeItem.
    Não chama item.save() automaticamente para permitir uso tanto em memória quanto em lote.
    """
    empresa = nfe.empresa
    dest = nfe.destinatario
    crt = empresa.crt_nfe or 1
    uf_emit = (empresa.uf_web_service_nfe or 'PR').upper()
    uf_dest = obter_uf_pessoa(dest) or uf_emit
    cmun_dest = obter_cmun_pessoa(dest) or (str(empresa.cidade_sede.codigo_ibge).zfill(7) if empresa.cidade_sede else '4106902')
    id_dest = nfe.id_dest or determinar_id_dest(uf_emit, uf_dest, modelo=nfe.modelo)
    ind_ie_dest = determinar_ind_ie_dest(dest, modelo=nfe.modelo)

    if regra is None:
        regra = resolver_regra_item(
            empresa=empresa,
            produto=item.produto,
            destinatario=dest,
            modelo=nfe.modelo,
            id_dest=id_dest,
            cfop_override=item.cfop,
        )

    v_prod = q2(item.valor_total)
    v_frete = q2(item.valor_frete)
    v_seg = q2(item.valor_seguro)
    v_out = q2(item.valor_outras)
    v_desc = q2(item.valor_desconto)

    # 1. IPI
    ipi = calcular_ipi_item(v_prod, v_frete, v_seg, v_out, regra)
    # 2. ICMS / CSOSN / ST / FCP / DIFAL
    icms = calcular_icms_item(
        v_prod, v_frete, v_seg, v_out, v_desc, ipi['valor_ipi'],
        crt=crt, id_dest=id_dest, consumo_final=bool(nfe.consumo_final),
        ind_ie_dest=ind_ie_dest, regra=regra,
    )
    # 3. PIS / COFINS
    pc = calcular_pis_cofins_item(
        v_prod, v_frete, v_seg, v_out, v_desc, icms['valor_icms'],
        crt=crt, regra=regra,
    )
    # 4. Reforma Tributária (IBS / CBS / IS)
    rtc = calcular_reforma_tributaria_item(
        v_prod, v_frete, v_seg, v_out, v_desc,
        valor_icms=icms['valor_icms'],
        valor_pis=pc['valor_pis'],
        valor_cofins=pc['valor_cofins'],
        uf_destino=uf_dest,
        cmun_destino=cmun_dest,
        regra=regra,
        habilitado=bool(getattr(empresa, 'habilitar_reforma_tributaria', True)),
        ano_referencia=ano_referencia or (nfe.data_emissao.year if nfe.data_emissao else None),
    )

    item.cfop = regra.cfop
    item.origem = regra.origem
    item.c_benef = regra.c_benef

    for dados in (ipi, icms, pc, rtc):
        for campo, val in dados.items():
            setattr(item, campo, val)

    return item


def recalcular_totais_nfe(nfe, itens=None, salvar: bool = False):
    """
    Recalcula todos os totais da NFe a partir de seus itens, garantindo fechamento exato de vNF e vNFTot.
    Fórmula oficial SEFAZ (Rejeição 610):
      vNF = vProd - vDesc + vST + vFCPST + vFrete + vSeg + vOutro + vIPI - vICMSDeson
    """
    if itens is None:
        itens = list(nfe.itens.all())

    def _soma(attr):
        return q2(sum((Decimal(str(getattr(i, attr, 0) or 0)) for i in itens), Decimal('0.00')))

    nfe.valor_total_produtos = _soma('valor_total')
    nfe.valor_frete = _soma('valor_frete')
    nfe.valor_seguro = _soma('valor_seguro')
    nfe.valor_desconto = _soma('valor_desconto')
    nfe.valor_outras_despesas = _soma('valor_outras')

    nfe.valor_base_calculo_icms = _soma('base_calculo_icms')
    nfe.valor_icms = _soma('valor_icms')
    nfe.valor_icms_deson = _soma('valor_icms_deson')
    nfe.valor_fcp = _soma('valor_fcp')
    nfe.valor_base_calculo_icms_st = _soma('base_calculo_icms_st')
    nfe.valor_icms_st = _soma('valor_icms_st')
    nfe.valor_fcp_st = _soma('valor_fcp_st')
    nfe.valor_fcp_uf_dest = _soma('valor_fcp_uf_dest')
    nfe.valor_icms_uf_dest = _soma('valor_icms_uf_dest')
    nfe.valor_icms_uf_remet = _soma('valor_icms_uf_remet')

    nfe.valor_ipi = _soma('valor_ipi')
    nfe.valor_pis = _soma('valor_pis')
    nfe.valor_cofins = _soma('valor_cofins')

    nfe.valor_total = max(
        Decimal('0.00'),
        q2(
            nfe.valor_total_produtos
            - nfe.valor_desconto
            + nfe.valor_icms_st
            + nfe.valor_fcp_st
            + nfe.valor_frete
            + nfe.valor_seguro
            + nfe.valor_outras_despesas
            + nfe.valor_ipi
            - nfe.valor_icms_deson
        ),
    )

    # Totais Reforma Tributária (NT 2025.002)
    nfe.valor_bc_ibs_cbs = _soma('base_calculo_ibs_cbs')
    nfe.valor_ibs_uf = _soma('valor_ibs_uf')
    nfe.valor_ibs_mun = _soma('valor_ibs_mun')
    nfe.valor_ibs = _soma('valor_ibs')
    nfe.valor_cbs = _soma('valor_cbs')
    nfe.valor_is = _soma('valor_is')
    # Em 2026 (ano-teste), IBS/CBS não somam ao financeiro a pagar, mas vNFTot no XML RTC soma vNF + vIBS + vCBS + vIS quando aplicável
    nfe.valor_nf_tot = q2(nfe.valor_total + nfe.valor_ibs + nfe.valor_cbs + nfe.valor_is)

    if salvar:
        nfe.save(update_fields=[
            'valor_total_produtos', 'valor_frete', 'valor_seguro', 'valor_desconto',
            'valor_outras_despesas', 'valor_base_calculo_icms', 'valor_icms',
            'valor_icms_deson', 'valor_fcp', 'valor_base_calculo_icms_st',
            'valor_icms_st', 'valor_fcp_st', 'valor_fcp_uf_dest',
            'valor_icms_uf_dest', 'valor_icms_uf_remet', 'valor_ipi',
            'valor_pis', 'valor_cofins', 'valor_total',
            'valor_bc_ibs_cbs', 'valor_ibs_uf', 'valor_ibs_mun',
            'valor_ibs', 'valor_cbs', 'valor_is', 'valor_nf_tot',
        ])

    return nfe
