"""
Motor de Cálculo da NFS-e (ISS próprio/retido, Simples Nacional, Retenções Federais e Reforma Tributária IBS/CBS).
"""

from datetime import date
from decimal import Decimal

from apps.fiscal.engine.reforma_tributaria import buscar_aliquotas_rtc, buscar_classificacao_rtc


def q2(v) -> Decimal:
    return Decimal(str(v or 0)).quantize(Decimal('0.01'))


def q4(v) -> Decimal:
    return Decimal(str(v or 0)).quantize(Decimal('0.0001'))


def calcular_tributos_nfse(nfse, servico_fiscal=None, ano_referencia: int | None = None):
    """
    Calcula base de cálculo, ISS, retenções federais, valor líquido e IBS/CBS (LC 214/2025) na instância NFSe.
    """
    empresa = nfse.empresa
    crt = empresa.crt_nfe or 1
    is_sn = crt in (1, 2, 4)
    nfse.optante_simples_nacional = is_sn

    v_serv = max(Decimal('0.00'), q2(nfse.valor_servicos))
    v_ded = max(Decimal('0.00'), q2(nfse.valor_deducoes))
    v_desc = max(Decimal('0.00'), q2(nfse.valor_desconto))
    bc = max(Decimal('0.00'), q2(v_serv - v_ded - v_desc))
    nfse.base_calculo = bc

    # Alíquota ISS
    aliq_iss = q2(nfse.aliquota_iss)
    if aliq_iss == 0 and servico_fiscal is not None:
        aliq_iss = q2(servico_fiscal.aliquota_iss)
        nfse.aliquota_iss = aliq_iss

    v_iss = q2(bc * aliq_iss / Decimal('100')) if aliq_iss > 0 else Decimal('0.00')
    nfse.valor_iss = v_iss

    # Retenções federais (calcula a partir do servico_fiscal se não informadas manualmente)
    if servico_fiscal is not None:
        for campo_val, campo_aliq in [
            ('valor_inss', 'aliquota_inss'),
            ('valor_ir', 'aliquota_ir'),
            ('valor_pis', 'aliquota_pis'),
            ('valor_cofins', 'aliquota_cofins'),
            ('valor_csll', 'aliquota_csll'),
        ]:
            if q2(getattr(nfse, campo_val, 0)) == 0:
                aliq_ret = q2(getattr(servico_fiscal, campo_aliq, 0))
                if aliq_ret > 0:
                    setattr(nfse, campo_val, q2(bc * aliq_ret / Decimal('100')))

    total_retencoes = (
        (v_iss if nfse.iss_retido else Decimal('0.00'))
        + q2(nfse.valor_inss)
        + q2(nfse.valor_ir)
        + q2(nfse.valor_pis)
        + q2(nfse.valor_cofins)
        + q2(nfse.valor_csll)
    )
    nfse.valor_liquido = max(Decimal('0.00'), q2(bc - total_retencoes))

    # Reforma Tributária (IBS / CBS sobre serviços — LC 214/2025)
    if getattr(empresa, 'habilitar_reforma_tributaria', True):
        ano = ano_referencia or (nfse.data_competencia.year if nfse.data_competencia else date.today().year)
        uf = (empresa.uf_web_service_nfe or 'PR').upper()
        c_mun = (nfse.codigo_municipio_prestacao or '').strip()

        cst = (nfse.cst_ibs_cbs or (servico_fiscal.cst_ibs_cbs if servico_fiscal else '') or '000').zfill(3)
        c_class = (nfse.c_class_trib or (servico_fiscal.c_class_trib if servico_fiscal else '') or '000001').zfill(6)
        cls = buscar_classificacao_rtc(c_class)
        p_red_ibs = q4(cls.p_red_ibs) if cls else Decimal('0.0000')
        p_red_cbs = q4(cls.p_red_cbs) if cls else Decimal('0.0000')

        p_cbs, p_ibs_uf, p_ibs_mun = buscar_aliquotas_rtc(ano, uf, c_mun)
        bc_rtc = max(Decimal('0.00'), q2(bc - (Decimal('0.00') if is_sn else v_iss)))

        p_ibs_uf_efet = q4(p_ibs_uf * (Decimal('100') - p_red_ibs) / Decimal('100'))
        p_ibs_mun_efet = q4(p_ibs_mun * (Decimal('100') - p_red_ibs) / Decimal('100'))
        p_cbs_efet = q4(p_cbs * (Decimal('100') - p_red_cbs) / Decimal('100'))

        nfse.cst_ibs_cbs = cst
        nfse.c_class_trib = c_class
        nfse.base_calculo_ibs_cbs = bc_rtc
        nfse.aliquota_ibs_uf = p_ibs_uf
        nfse.aliquota_ibs_mun = p_ibs_mun
        nfse.aliquota_cbs = p_cbs
        nfse.valor_ibs = q2(bc_rtc * (p_ibs_uf_efet + p_ibs_mun_efet) / Decimal('100'))
        nfse.valor_cbs = q2(bc_rtc * p_cbs_efet / Decimal('100'))
    else:
        nfse.cst_ibs_cbs = ''
        nfse.c_class_trib = ''
        nfse.base_calculo_ibs_cbs = Decimal('0.00')
        nfse.valor_ibs = Decimal('0.00')
        nfse.valor_cbs = Decimal('0.00')

    return nfse
