"""
Builder completo de XML NF-e (modelo 55) e NFC-e (modelo 65) versão 4.00
com conformidade total ao schema oficial PL_010i (NT 2025.002 — Reforma Tributária IBS/CBS/IS).
"""

import base64
import hashlib
from decimal import Decimal
from django.utils import timezone
from lxml import etree

from apps.cadastros.models import EnderecoPessoa
from apps.fiscal.engine.resolver import determinar_ind_ie_dest
from apps.fiscal.sefaz.endpoints import UF_PARA_CODIGO
from .qrcode_nfce import gerar_url_qrcode_nfce

NS_NFE = 'http://www.portalfiscal.inf.br/nfe'
AMBIENTE_NFE = {'H': '2', 'P': '1'}

CSTS_RTC_SEM_GRUPO = {'400', '410', '550'}


def _digits(val) -> str:
    return ''.join(filter(str.isdigit, str(val or '')))


def _fmt_cnpj(val) -> str:
    return _digits(val)[-14:].zfill(14)


def _fmt_cpf(val) -> str:
    return _digits(val)[-11:].zfill(11)


def _fmt_fone(val) -> str:
    d = _digits(val)
    if 6 <= len(d) <= 14:
        return d
    return d[:14] if len(d) > 14 else ''


def _d2(val) -> str:
    return f'{Decimal(str(val or 0)):.2f}'


def _d4(val) -> str:
    return f'{Decimal(str(val or 0)):.4f}'


def _d_qty(val) -> str:
    return f'{Decimal(str(val or 0)):.4f}'


def _d_unit(val) -> str:
    return f'{Decimal(str(val or 0)):.4f}'


def _el(tag: str, text=None, attrs=None):
    elem = etree.Element(f'{{{NS_NFE}}}{tag}', nsmap={None: NS_NFE})
    if text is not None:
        elem.text = str(text)
    if attrs:
        for k, v in attrs.items():
            elem.set(k, str(v))
    return elem


def _sub(parent, tag: str, text=None, attrs=None):
    elem = _el(tag, text, attrs)
    parent.append(elem)
    return elem


def _get_endereco(pessoa):
    if pessoa is None:
        return None
    try:
        return pessoa.endereco_principal_rel.endereco
    except (EnderecoPessoa.DoesNotExist, AttributeError):
        return pessoa.enderecos.first()


def _add_endereco(parent, endereco, nome_tag: str):
    if endereco is None:
        return None
    ender = _sub(parent, nome_tag)
    cidade = endereco.cidade
    _sub(ender, 'xLgr', (str(endereco.logradouro or 'NAO INFORMADO').strip())[:60])
    _sub(ender, 'nro', (str(endereco.numero or 'S/N').strip())[:60])
    if endereco.complemento:
        _sub(ender, 'xCpl', str(endereco.complemento).strip()[:60])
    _sub(ender, 'xBairro', (str(endereco.bairro or 'CENTRO').strip())[:60])
    _sub(ender, 'cMun', str(cidade.codigo_ibge).zfill(7))
    _sub(ender, 'xMun', str(cidade.nome).strip()[:60])
    _sub(ender, 'UF', cidade.estado.uf.upper())
    cep = _digits(endereco.cep)
    if cep:
        _sub(ender, 'CEP', cep.zfill(8)[:8])
    _sub(ender, 'cPais', '1058')
    _sub(ender, 'xPais', 'BRASIL')
    fone = _fmt_fone(getattr(endereco.pessoa, 'telefone_fixo', None) or getattr(endereco.pessoa, 'celular_principal', None))
    if fone:
        _sub(ender, 'fone', fone)
    return ender


def _normalizar_gtin(ean: str) -> str:
    d = _digits(ean)
    if len(d) in (8, 12, 13, 14):
        return d
    return 'SEM GTIN'


def _build_icms(imposto, item, crt: int):
    icms = _sub(imposto, 'ICMS')
    orig = str(item.origem or '0')[:1]

    if crt in (1, 2, 4):
        csosn = (item.csosn or '102').strip()
        if csosn == '101':
            g = _sub(icms, 'ICMSSN101')
            _sub(g, 'orig', orig)
            _sub(g, 'CSOSN', '101')
            _sub(g, 'pCredSN', _d2(item.aliquota_credito_sn))
            _sub(g, 'vCredICMSSN', _d2(item.valor_credito_sn))
        elif csosn in ('102', '103', '300', '400'):
            g = _sub(icms, 'ICMSSN102')
            _sub(g, 'orig', orig)
            _sub(g, 'CSOSN', csosn)
        elif csosn == '201':
            g = _sub(icms, 'ICMSSN201')
            _sub(g, 'orig', orig)
            _sub(g, 'CSOSN', '201')
            _sub(g, 'modBCST', str(item.modalidade_bc_icms_st or 4))
            if Decimal(str(item.aliquota_mva or 0)) > 0:
                _sub(g, 'pMVAST', _d2(item.aliquota_mva))
            if Decimal(str(item.reducao_bc_icms_st or 0)) > 0:
                _sub(g, 'pRedBCST', _d2(item.reducao_bc_icms_st))
            _sub(g, 'vBCST', _d2(item.base_calculo_icms_st))
            _sub(g, 'pICMSST', _d2(item.aliquota_icms_st))
            _sub(g, 'vICMSST', _d2(item.valor_icms_st))
            if Decimal(str(item.valor_fcp_st or 0)) > 0:
                _sub(g, 'vBCFCPST', _d2(item.base_calculo_fcp_st))
                _sub(g, 'pFCPST', _d2(item.aliquota_fcp_st))
                _sub(g, 'vFCPST', _d2(item.valor_fcp_st))
            _sub(g, 'pCredSN', _d2(item.aliquota_credito_sn))
            _sub(g, 'vCredICMSSN', _d2(item.valor_credito_sn))
        elif csosn in ('202', '203'):
            g = _sub(icms, 'ICMSSN202')
            _sub(g, 'orig', orig)
            _sub(g, 'CSOSN', csosn)
            _sub(g, 'modBCST', str(item.modalidade_bc_icms_st or 4))
            if Decimal(str(item.aliquota_mva or 0)) > 0:
                _sub(g, 'pMVAST', _d2(item.aliquota_mva))
            if Decimal(str(item.reducao_bc_icms_st or 0)) > 0:
                _sub(g, 'pRedBCST', _d2(item.reducao_bc_icms_st))
            _sub(g, 'vBCST', _d2(item.base_calculo_icms_st))
            _sub(g, 'pICMSST', _d2(item.aliquota_icms_st))
            _sub(g, 'vICMSST', _d2(item.valor_icms_st))
            if Decimal(str(item.valor_fcp_st or 0)) > 0:
                _sub(g, 'vBCFCPST', _d2(item.base_calculo_fcp_st))
                _sub(g, 'pFCPST', _d2(item.aliquota_fcp_st))
                _sub(g, 'vFCPST', _d2(item.valor_fcp_st))
        elif csosn == '500':
            g = _sub(icms, 'ICMSSN500')
            _sub(g, 'orig', orig)
            _sub(g, 'CSOSN', '500')
        else:
            g = _sub(icms, 'ICMSSN900')
            _sub(g, 'orig', orig)
            _sub(g, 'CSOSN', '900')
            if Decimal(str(item.base_calculo_icms or 0)) > 0:
                _sub(g, 'modBC', str(item.modalidade_bc_icms or 3))
                _sub(g, 'vBC', _d2(item.base_calculo_icms))
                if Decimal(str(item.reducao_bc_icms or 0)) > 0:
                    _sub(g, 'pRedBC', _d2(item.reducao_bc_icms))
                _sub(g, 'pICMS', _d2(item.aliquota_icms))
                _sub(g, 'vICMS', _d2(item.valor_icms))
            if Decimal(str(item.base_calculo_icms_st or 0)) > 0:
                _sub(g, 'modBCST', str(item.modalidade_bc_icms_st or 4))
                if Decimal(str(item.aliquota_mva or 0)) > 0:
                    _sub(g, 'pMVAST', _d2(item.aliquota_mva))
                if Decimal(str(item.reducao_bc_icms_st or 0)) > 0:
                    _sub(g, 'pRedBCST', _d2(item.reducao_bc_icms_st))
                _sub(g, 'vBCST', _d2(item.base_calculo_icms_st))
                _sub(g, 'pICMSST', _d2(item.aliquota_icms_st))
                _sub(g, 'vICMSST', _d2(item.valor_icms_st))
        return

    # Regime Normal (CRT 3)
    cst = (item.cst_icms or '00').strip().zfill(2)
    if cst == '00':
        g = _sub(icms, 'ICMS00')
        _sub(g, 'orig', orig)
        _sub(g, 'CST', '00')
        _sub(g, 'modBC', str(item.modalidade_bc_icms or 3))
        _sub(g, 'vBC', _d2(item.base_calculo_icms))
        _sub(g, 'pICMS', _d2(item.aliquota_icms))
        _sub(g, 'vICMS', _d2(item.valor_icms))
        if Decimal(str(item.valor_fcp or 0)) > 0:
            _sub(g, 'pFCP', _d2(item.aliquota_fcp))
            _sub(g, 'vFCP', _d2(item.valor_fcp))
    elif cst == '10':
        g = _sub(icms, 'ICMS10')
        _sub(g, 'orig', orig)
        _sub(g, 'CST', '10')
        _sub(g, 'modBC', str(item.modalidade_bc_icms or 3))
        _sub(g, 'vBC', _d2(item.base_calculo_icms))
        _sub(g, 'pICMS', _d2(item.aliquota_icms))
        _sub(g, 'vICMS', _d2(item.valor_icms))
        if Decimal(str(item.valor_fcp or 0)) > 0:
            _sub(g, 'vBCFCP', _d2(item.base_calculo_fcp))
            _sub(g, 'pFCP', _d2(item.aliquota_fcp))
            _sub(g, 'vFCP', _d2(item.valor_fcp))
        _sub(g, 'modBCST', str(item.modalidade_bc_icms_st or 4))
        if Decimal(str(item.aliquota_mva or 0)) > 0:
            _sub(g, 'pMVAST', _d2(item.aliquota_mva))
        if Decimal(str(item.reducao_bc_icms_st or 0)) > 0:
            _sub(g, 'pRedBCST', _d2(item.reducao_bc_icms_st))
        _sub(g, 'vBCST', _d2(item.base_calculo_icms_st))
        _sub(g, 'pICMSST', _d2(item.aliquota_icms_st))
        _sub(g, 'vICMSST', _d2(item.valor_icms_st))
        if Decimal(str(item.valor_fcp_st or 0)) > 0:
            _sub(g, 'vBCFCPST', _d2(item.base_calculo_fcp_st))
            _sub(g, 'pFCPST', _d2(item.aliquota_fcp_st))
            _sub(g, 'vFCPST', _d2(item.valor_fcp_st))
    elif cst == '20':
        g = _sub(icms, 'ICMS20')
        _sub(g, 'orig', orig)
        _sub(g, 'CST', '20')
        _sub(g, 'modBC', str(item.modalidade_bc_icms or 3))
        _sub(g, 'pRedBC', _d2(item.reducao_bc_icms))
        _sub(g, 'vBC', _d2(item.base_calculo_icms))
        _sub(g, 'pICMS', _d2(item.aliquota_icms))
        _sub(g, 'vICMS', _d2(item.valor_icms))
        if Decimal(str(item.valor_fcp or 0)) > 0:
            _sub(g, 'vBCFCP', _d2(item.base_calculo_fcp))
            _sub(g, 'pFCP', _d2(item.aliquota_fcp))
            _sub(g, 'vFCP', _d2(item.valor_fcp))
        if Decimal(str(item.valor_icms_deson or 0)) > 0 and item.motivo_desoneracao:
            _sub(g, 'vICMSDeson', _d2(item.valor_icms_deson))
            _sub(g, 'motDesICMS', item.motivo_desoneracao)
    elif cst == '30':
        g = _sub(icms, 'ICMS30')
        _sub(g, 'orig', orig)
        _sub(g, 'CST', '30')
        _sub(g, 'modBCST', str(item.modalidade_bc_icms_st or 4))
        if Decimal(str(item.aliquota_mva or 0)) > 0:
            _sub(g, 'pMVAST', _d2(item.aliquota_mva))
        if Decimal(str(item.reducao_bc_icms_st or 0)) > 0:
            _sub(g, 'pRedBCST', _d2(item.reducao_bc_icms_st))
        _sub(g, 'vBCST', _d2(item.base_calculo_icms_st))
        _sub(g, 'pICMSST', _d2(item.aliquota_icms_st))
        _sub(g, 'vICMSST', _d2(item.valor_icms_st))
    elif cst in ('40', '41', '50'):
        g = _sub(icms, 'ICMS40')
        _sub(g, 'orig', orig)
        _sub(g, 'CST', cst)
        if Decimal(str(item.valor_icms_deson or 0)) > 0 and item.motivo_desoneracao:
            _sub(g, 'vICMSDeson', _d2(item.valor_icms_deson))
            _sub(g, 'motDesICMS', item.motivo_desoneracao)
    elif cst == '51':
        g = _sub(icms, 'ICMS51')
        _sub(g, 'orig', orig)
        _sub(g, 'CST', '51')
        if Decimal(str(item.base_calculo_icms or 0)) > 0:
            _sub(g, 'modBC', str(item.modalidade_bc_icms or 3))
            if Decimal(str(item.reducao_bc_icms or 0)) > 0:
                _sub(g, 'pRedBC', _d2(item.reducao_bc_icms))
            _sub(g, 'vBC', _d2(item.base_calculo_icms))
            _sub(g, 'pICMS', _d2(item.aliquota_icms))
            _sub(g, 'vICMSOp', _d2(item.valor_icms))
            _sub(g, 'pDif', '100.00')
            _sub(g, 'vICMSDif', _d2(item.valor_icms))
            _sub(g, 'vICMS', '0.00')
    elif cst == '60':
        g = _sub(icms, 'ICMS60')
        _sub(g, 'orig', orig)
        _sub(g, 'CST', '60')
    elif cst == '70':
        g = _sub(icms, 'ICMS70')
        _sub(g, 'orig', orig)
        _sub(g, 'CST', '70')
        _sub(g, 'modBC', str(item.modalidade_bc_icms or 3))
        _sub(g, 'pRedBC', _d2(item.reducao_bc_icms))
        _sub(g, 'vBC', _d2(item.base_calculo_icms))
        _sub(g, 'pICMS', _d2(item.aliquota_icms))
        _sub(g, 'vICMS', _d2(item.valor_icms))
        _sub(g, 'modBCST', str(item.modalidade_bc_icms_st or 4))
        if Decimal(str(item.aliquota_mva or 0)) > 0:
            _sub(g, 'pMVAST', _d2(item.aliquota_mva))
        if Decimal(str(item.reducao_bc_icms_st or 0)) > 0:
            _sub(g, 'pRedBCST', _d2(item.reducao_bc_icms_st))
        _sub(g, 'vBCST', _d2(item.base_calculo_icms_st))
        _sub(g, 'pICMSST', _d2(item.aliquota_icms_st))
        _sub(g, 'vICMSST', _d2(item.valor_icms_st))
    else:
        g = _sub(icms, 'ICMS90')
        _sub(g, 'orig', orig)
        _sub(g, 'CST', '90')
        if Decimal(str(item.base_calculo_icms or 0)) > 0:
            _sub(g, 'modBC', str(item.modalidade_bc_icms or 3))
            _sub(g, 'vBC', _d2(item.base_calculo_icms))
            if Decimal(str(item.reducao_bc_icms or 0)) > 0:
                _sub(g, 'pRedBC', _d2(item.reducao_bc_icms))
            _sub(g, 'pICMS', _d2(item.aliquota_icms))
            _sub(g, 'vICMS', _d2(item.valor_icms))


def _build_ipi(imposto, item):
    cst = (item.cst_ipi or '').strip()
    if not cst:
        return
    ipi = _sub(imposto, 'IPI')
    _sub(ipi, 'cEnq', (item.c_enq_ipi or '999')[:3])
    if cst in ('00', '49', '50', '99'):
        trib = _sub(ipi, 'IPITrib')
        _sub(trib, 'CST', cst)
        _sub(trib, 'vBC', _d2(item.base_calculo_ipi))
        _sub(trib, 'pIPI', _d2(item.aliquota_ipi))
        _sub(trib, 'vIPI', _d2(item.valor_ipi))
    else:
        nt = _sub(ipi, 'IPINT')
        _sub(nt, 'CST', cst)


def _build_pis_cofins(imposto, item, tipo: str, prefix: str):
    cst = (getattr(item, f'cst_{prefix}', '') or '49').strip().zfill(2)
    bc = Decimal(str(getattr(item, f'base_calculo_{prefix}', 0) or 0))
    aliq = Decimal(str(getattr(item, f'aliquota_{prefix}', 0) or 0))
    valor = Decimal(str(getattr(item, f'valor_{prefix}', 0) or 0))

    elem = _sub(imposto, tipo)
    if cst in ('01', '02'):
        sub = _sub(elem, f'{tipo}Aliq')
        _sub(sub, 'CST', cst)
        _sub(sub, 'vBC', _d2(bc))
        _sub(sub, f'p{tipo}', _d4(aliq))
        _sub(sub, f'v{tipo}', _d2(valor))
    elif cst in ('04', '05', '06', '07', '08', '09'):
        sub = _sub(elem, f'{tipo}NT')
        _sub(sub, 'CST', cst)
    else:
        # CST 49, 50..99 exigem PISOutr / COFINSOutr conforme XSD!
        sub = _sub(elem, f'{tipo}Outr')
        _sub(sub, 'CST', cst)
        _sub(sub, 'vBC', _d2(bc))
        _sub(sub, f'p{tipo}', _d4(aliq))
        _sub(sub, f'v{tipo}', _d2(valor))


def _build_difal(imposto, item):
    if Decimal(str(item.base_calculo_uf_dest or 0)) <= 0:
        return
    uf_dest = _sub(imposto, 'ICMSUFDest')
    _sub(uf_dest, 'vBCUFDest', _d2(item.base_calculo_uf_dest))
    if Decimal(str(item.valor_fcp_uf_dest or 0)) > 0:
        _sub(uf_dest, 'vBCFCPUFDest', _d2(item.base_calculo_uf_dest))
        _sub(uf_dest, 'pFCPUFDest', _d2(item.aliquota_fcp_uf_dest))
    _sub(uf_dest, 'pICMSUFDest', _d2(item.aliquota_icms_uf_dest))
    _sub(uf_dest, 'pICMSInter', _d2(item.aliquota_icms_inter))
    _sub(uf_dest, 'pICMSInterPart', '100.00')
    if Decimal(str(item.valor_fcp_uf_dest or 0)) > 0:
        _sub(uf_dest, 'vFCPUFDest', _d2(item.valor_fcp_uf_dest))
    _sub(uf_dest, 'vICMSUFDest', _d2(item.valor_icms_uf_dest))
    _sub(uf_dest, 'vICMSUFRemet', _d2(item.valor_icms_uf_remet))


def _build_reforma_item(imposto, item):
    """Gera grupos <IS> e <IBSCBS> dentro de <imposto> conforme PL_010i / NT 2025.002."""
    # 1. Imposto Seletivo (IS)
    if item.cst_is and item.c_class_trib_is:
        g_is = _sub(imposto, 'IS')
        _sub(g_is, 'CSTIS', str(item.cst_is).zfill(3))
        _sub(g_is, 'cClassTribIS', str(item.c_class_trib_is).zfill(6))
        if Decimal(str(item.base_calculo_is or 0)) > 0:
            _sub(g_is, 'vBCIS', _d2(item.base_calculo_is))
            _sub(g_is, 'pIS', _d4(item.aliquota_is))
            _sub(g_is, 'vIS', _d2(item.valor_is))

    # 2. IBS / CBS
    if not item.cst_ibs_cbs or not item.c_class_trib:
        return

    cst = str(item.cst_ibs_cbs).zfill(3)
    ibscbs = _sub(imposto, 'IBSCBS')
    _sub(ibscbs, 'CST', cst)
    _sub(ibscbs, 'cClassTrib', str(item.c_class_trib).zfill(6))

    if cst in CSTS_RTC_SEM_GRUPO:
        return

    g_ibscbs = _sub(ibscbs, 'gIBSCBS')
    _sub(g_ibscbs, 'vBC', _d2(item.base_calculo_ibs_cbs))

    # gIBSUF
    g_uf = _sub(g_ibscbs, 'gIBSUF')
    p_uf = Decimal(str(item.aliquota_ibs_uf or 0))
    red_uf = Decimal(str(item.reducao_ibs_uf or 0))
    _sub(g_uf, 'pIBSUF', _d4(p_uf))
    if red_uf > 0:
        g_red = _sub(g_uf, 'gRed')
        _sub(g_red, 'pRedAliq', _d4(red_uf))
        _sub(g_red, 'pAliqEfet', _d4(p_uf * (Decimal('100') - red_uf) / Decimal('100')))
    _sub(g_uf, 'vIBSUF', _d2(item.valor_ibs_uf))

    # gIBSMun
    g_mun = _sub(g_ibscbs, 'gIBSMun')
    p_mun = Decimal(str(item.aliquota_ibs_mun or 0))
    red_mun = Decimal(str(item.reducao_ibs_mun or 0))
    _sub(g_mun, 'pIBSMun', _d4(p_mun))
    if red_mun > 0:
        g_red_m = _sub(g_mun, 'gRed')
        _sub(g_red_m, 'pRedAliq', _d4(red_mun))
        _sub(g_red_m, 'pAliqEfet', _d4(p_mun * (Decimal('100') - red_mun) / Decimal('100')))
    _sub(g_mun, 'vIBSMun', _d2(item.valor_ibs_mun))

    _sub(g_ibscbs, 'vIBS', _d2(item.valor_ibs))

    # gCBS
    g_cbs = _sub(g_ibscbs, 'gCBS')
    p_cbs = Decimal(str(item.aliquota_cbs or 0))
    red_cbs = Decimal(str(item.reducao_cbs or 0))
    _sub(g_cbs, 'pCBS', _d4(p_cbs))
    if red_cbs > 0:
        g_red_c = _sub(g_cbs, 'gRed')
        _sub(g_red_c, 'pRedAliq', _d4(red_cbs))
        _sub(g_red_c, 'pAliqEfet', _d4(p_cbs * (Decimal('100') - red_cbs) / Decimal('100')))
    _sub(g_cbs, 'vCBS', _d2(item.valor_cbs))


def build_nfe_xml(nfe, incluir_supl_nfce: bool = True, digest_value_b64: str = '') -> bytes:
    """
    Constrói o XML completo <NFe> (v4.00 + NT 2025.002 / PL_010i) pronto para assinatura e validação XSD.
    """
    empresa = nfe.empresa
    emit_pessoa = empresa.pessoa
    dest_pessoa = nfe.destinatario
    is_homolog = empresa.ambiente_destino == 'H'
    is_nfce = str(nfe.modelo) == '65'
    crt = empresa.crt_nfe or 1
    itens = list(nfe.itens.all())

    root = _el('NFe')
    inf_nfe = _sub(root, 'infNFe', attrs={'Id': f'NFe{nfe.chave_acesso}', 'versao': '4.00'})

    # ===================== 1. ide =====================
    ide = _sub(inf_nfe, 'ide')
    c_uf = UF_PARA_CODIGO.get((empresa.uf_web_service_nfe or 'PR').upper(), '41')
    c_mun_fg = str(empresa.cidade_sede.codigo_ibge).zfill(7) if empresa.cidade_sede else '4106902'
    cnf_field = nfe.chave_acesso[35:43] if len(nfe.chave_acesso) >= 43 else '00000001'
    tp_nf = '0' if int(nfe.tipo_operacao or 1) in (0, 2) else '1'

    _sub(ide, 'cUF', c_uf)
    _sub(ide, 'cNF', cnf_field)
    _sub(ide, 'natOp', (nfe.natureza_operacao or 'VENDA')[:60])
    _sub(ide, 'mod', str(nfe.modelo))
    _sub(ide, 'serie', str(nfe.serie))
    _sub(ide, 'nNF', str(nfe.numero))
    local_dt = timezone.localtime(nfe.data_emissao)
    _sub(ide, 'dhEmi', local_dt.isoformat(timespec='seconds'))
    _sub(ide, 'tpNF', tp_nf)
    _sub(ide, 'idDest', '1' if is_nfce else str(nfe.id_dest or 1))
    _sub(ide, 'cMunFG', c_mun_fg)
    if nfe.c_mun_fg_ibs and int(nfe.presenca_comprador or 1) == 5 and dest_pessoa is None:
        _sub(ide, 'cMunFGIBS', str(nfe.c_mun_fg_ibs).zfill(7))
    _sub(ide, 'tpImp', '4' if is_nfce else '1')
    _sub(ide, 'tpEmis', str(nfe.tipo_emissao or 1))
    _sub(ide, 'cDV', nfe.chave_acesso[-1])
    _sub(ide, 'tpAmb', AMBIENTE_NFE.get(empresa.ambiente_destino, '2'))
    _sub(ide, 'finNFe', str(nfe.finalidade or 1))
    _sub(ide, 'indFinal', '1' if (is_nfce or nfe.consumo_final) else '0')
    ind_pres = str(nfe.presenca_comprador if nfe.presenca_comprador is not None else 1)
    if is_nfce and ind_pres not in ('1', '4'):
        ind_pres = '1'
    _sub(ide, 'indPres', ind_pres)
    if nfe.ind_intermed in ('0', '1'):
        _sub(ide, 'indIntermed', nfe.ind_intermed)
    elif ind_pres in ('2', '3', '4', '9'):
        _sub(ide, 'indIntermed', '0')
    _sub(ide, 'procEmi', '0')
    _sub(ide, 'verProc', 'ERP Blanjos 2.0')

    # Contingência (dhCont e xJust obrigatórios quando tpEmis != 1)
    if int(nfe.tipo_emissao or 1) != 1:
        dh_cont = timezone.localtime(nfe.dh_contingencia or nfe.data_emissao)
        _sub(ide, 'dhCont', dh_cont.isoformat(timespec='seconds'))
        just_cont = (nfe.justificativa_contingencia or 'Indisponibilidade temporaria de comunicacao com a SEFAZ').strip()
        if len(just_cont) < 15:
            just_cont = just_cont.ljust(15, '.')
        _sub(ide, 'xJust', just_cont[:256])

    # NF-e referenciada (obrigatória em Devolução finNFe=4)
    chave_ref = ''.join(filter(str.isdigit, str(getattr(nfe, 'chave_nfe_referenciada', '') or '')))
    if len(chave_ref) == 44:
        nfref = _sub(ide, 'NFref')
        _sub(nfref, 'refNFe', chave_ref)

    # ===================== 2. emit =====================
    emit = _sub(inf_nfe, 'emit')
    _sub(emit, 'CNPJ', _fmt_cnpj(emit_pessoa.cpf_cnpj))
    # xNome DEVE ser Razão Social (não nome fantasia!)
    _sub(emit, 'xNome', (emit_pessoa.nome or empresa.nome_fantasia or 'EMPRESA')[:60])
    fantasia = (empresa.nome_fantasia or emit_pessoa.nome_fantasia or '')[:60]
    if fantasia:
        _sub(emit, 'xFant', fantasia)

    ender_emit = _get_endereco(emit_pessoa)
    if not ender_emit:
        raise ValueError(
            f'Empresa "{emit_pessoa.nome}" não possui endereço cadastrado. '
            'Cadastre um endereço principal antes de emitir documento fiscal.'
        )
    _add_endereco(emit, ender_emit, 'enderEmit')

    ie_emit = _digits(emit_pessoa.rg_ie)
    _sub(emit, 'IE', ie_emit or 'ISENTO')
    if getattr(empresa, 'iest', ''):
        _sub(emit, 'IEST', _digits(empresa.iest))
    if emit_pessoa.ins_municipal and empresa.cnae_fiscal:
        _sub(emit, 'IM', str(emit_pessoa.ins_municipal).strip()[:15])
        _sub(emit, 'CNAE', _digits(empresa.cnae_fiscal)[:7])
    _sub(emit, 'CRT', str(crt))

    # ===================== 3. dest =====================
    # Na NFC-e (65), <dest> é opcional (consumidor não identificado).
    if dest_pessoa is not None or not is_nfce:
        dest = _sub(inf_nfe, 'dest')
        if is_homolog and not is_nfce:
            _sub(dest, 'CNPJ', '99999999000191')
            _sub(dest, 'xNome', 'NF-E EMITIDA EM AMBIENTE DE HOMOLOGACAO - SEM VALOR FISCAL')
            ender_dest = _get_endereco(dest_pessoa) or ender_emit
            _add_endereco(dest, ender_dest, 'enderDest')
            _sub(dest, 'indIEDest', '9')
        elif dest_pessoa is not None:
            doc = _digits(dest_pessoa.cpf_cnpj)
            if len(doc) == 11:
                _sub(dest, 'CPF', doc)
            else:
                _sub(dest, 'CNPJ', doc[-14:].zfill(14))
            x_nome_dest = (
                'NF-E EMITIDA EM AMBIENTE DE HOMOLOGACAO - SEM VALOR FISCAL'
                if is_homolog
                else (dest_pessoa.nome or 'CONSUMIDOR')[:60]
            )
            _sub(dest, 'xNome', x_nome_dest)

            ender_dest = _get_endereco(dest_pessoa)
            if ender_dest:
                _add_endereco(dest, ender_dest, 'enderDest')
            elif not is_nfce:
                raise ValueError(
                    f'Destinatário "{dest_pessoa.nome}" não possui endereço cadastrado para emissão de NF-e.'
                )

            ind_ie = determinar_ind_ie_dest(dest_pessoa, modelo=nfe.modelo)
            _sub(dest, 'indIEDest', ind_ie)
            if ind_ie == '1' and dest_pessoa.rg_ie:
                _sub(dest, 'IE', _digits(dest_pessoa.rg_ie))
            if dest_pessoa.suframa and not is_nfce:
                _sub(dest, 'ISUF', _digits(dest_pessoa.suframa)[:9])
            email_dest = dest_pessoa.email_nfe or dest_pessoa.email
            if email_dest:
                _sub(dest, 'email', email_dest.strip()[:60])

    # ===================== 4. det (itens) =====================
    for item in itens:
        det = _sub(inf_nfe, 'det', attrs={'nItem': str(item.numero_item)})
        prod = _sub(det, 'prod')

        _sub(prod, 'cProd', str(item.codigo_produto)[:60])
        gtin = _normalizar_gtin(item.ean)
        _sub(prod, 'cEAN', gtin)

        nome_prod = (item.nome or 'PRODUTO')[:120]
        if is_homolog and is_nfce and item.numero_item == 1:
            nome_prod = 'NOTA FISCAL EMITIDA EM AMBIENTE DE HOMOLOGACAO - SEM VALOR FISCAL'
        _sub(prod, 'xProd', nome_prod)

        ncm = _digits(item.ncm).zfill(8)[:8] if _digits(item.ncm) else '00000000'
        _sub(prod, 'NCM', ncm)
        cest = _digits(item.cest)
        if cest and cest != '0000000':
            _sub(prod, 'CEST', cest.zfill(7)[:7])
        if item.c_benef:
            _sub(prod, 'cBenef', item.c_benef[:10])
        _sub(prod, 'CFOP', _digits(item.cfop).zfill(4)[:4])
        un = (item.unidade or 'UN')[:6]
        _sub(prod, 'uCom', un)
        _sub(prod, 'qCom', _d_qty(item.quantidade))
        _sub(prod, 'vUnCom', _d_unit(item.valor_unitario))
        _sub(prod, 'vProd', _d2(item.valor_total))
        _sub(prod, 'cEANTrib', gtin)
        _sub(prod, 'uTrib', un)
        _sub(prod, 'qTrib', _d_qty(item.quantidade))
        _sub(prod, 'vUnTrib', _d_unit(item.valor_unitario))

        if Decimal(str(item.valor_frete or 0)) > 0:
            _sub(prod, 'vFrete', _d2(item.valor_frete))
        if Decimal(str(item.valor_seguro or 0)) > 0:
            _sub(prod, 'vSeg', _d2(item.valor_seguro))
        if Decimal(str(item.valor_desconto or 0)) > 0:
            _sub(prod, 'vDesc', _d2(item.valor_desconto))
        if Decimal(str(item.valor_outras or 0)) > 0:
            _sub(prod, 'vOutro', _d2(item.valor_outras))
        _sub(prod, 'indTot', '1')

        # Impostos do item (ordem exata do XSD PL_010i)
        imposto = _sub(det, 'imposto')
        _build_icms(imposto, item, crt)
        _build_ipi(imposto, item)
        _build_pis_cofins(imposto, item, 'PIS', 'pis')
        _build_pis_cofins(imposto, item, 'COFINS', 'cofins')
        _build_difal(imposto, item)
        _build_reforma_item(imposto, item)

        if item.informacoes_adicionais:
            _sub(det, 'infAdProd', item.informacoes_adicionais[:500])

    # ===================== 5. total =====================
    total = _sub(inf_nfe, 'total')
    icms_tot = _sub(total, 'ICMSTot')
    _sub(icms_tot, 'vBC', _d2(nfe.valor_base_calculo_icms))
    _sub(icms_tot, 'vICMS', _d2(nfe.valor_icms))
    _sub(icms_tot, 'vICMSDeson', _d2(nfe.valor_icms_deson))
    if Decimal(str(nfe.valor_fcp_uf_dest or 0)) > 0:
        _sub(icms_tot, 'vFCPUFDest', _d2(nfe.valor_fcp_uf_dest))
    if Decimal(str(nfe.valor_icms_uf_dest or 0)) > 0:
        _sub(icms_tot, 'vICMSUFDest', _d2(nfe.valor_icms_uf_dest))
        _sub(icms_tot, 'vICMSUFRemet', _d2(nfe.valor_icms_uf_remet))
    _sub(icms_tot, 'vFCP', _d2(nfe.valor_fcp))
    _sub(icms_tot, 'vBCST', _d2(nfe.valor_base_calculo_icms_st))
    _sub(icms_tot, 'vST', _d2(nfe.valor_icms_st))
    _sub(icms_tot, 'vFCPST', _d2(nfe.valor_fcp_st))
    _sub(icms_tot, 'vFCPSTRet', '0.00')
    _sub(icms_tot, 'vProd', _d2(nfe.valor_total_produtos))
    _sub(icms_tot, 'vFrete', _d2(nfe.valor_frete))
    _sub(icms_tot, 'vSeg', _d2(nfe.valor_seguro))
    _sub(icms_tot, 'vDesc', _d2(nfe.valor_desconto))
    _sub(icms_tot, 'vII', '0.00')
    _sub(icms_tot, 'vIPI', _d2(nfe.valor_ipi))
    _sub(icms_tot, 'vIPIDevol', '0.00')
    _sub(icms_tot, 'vPIS', _d2(nfe.valor_pis))
    _sub(icms_tot, 'vCOFINS', _d2(nfe.valor_cofins))
    _sub(icms_tot, 'vOutro', _d2(nfe.valor_outras_despesas))
    _sub(icms_tot, 'vNF', _d2(nfe.valor_total))
    if Decimal(str(nfe.valor_aprox_tributos or 0)) > 0:
        _sub(icms_tot, 'vTotTrib', _d2(nfe.valor_aprox_tributos))

    # Totais Reforma Tributária (NT 2025.002 — ISTot, IBSCBSTot, vNFTot)
    tem_is = any(i.cst_is and i.c_class_trib_is for i in itens)
    tem_ibscbs = any(i.cst_ibs_cbs and i.c_class_trib for i in itens)
    if tem_is:
        is_tot = _sub(total, 'ISTot')
        _sub(is_tot, 'vIS', _d2(nfe.valor_is))
    if tem_ibscbs:
        ibscbs_tot = _sub(total, 'IBSCBSTot')
        _sub(ibscbs_tot, 'vBCIBSCBS', _d2(nfe.valor_bc_ibs_cbs))
        g_ibs = _sub(ibscbs_tot, 'gIBS')
        g_ibs_uf = _sub(g_ibs, 'gIBSUF')
        _sub(g_ibs_uf, 'vDif', '0.00')
        _sub(g_ibs_uf, 'vDevTrib', '0.00')
        _sub(g_ibs_uf, 'vIBSUF', _d2(nfe.valor_ibs_uf))
        g_ibs_mun = _sub(g_ibs, 'gIBSMun')
        _sub(g_ibs_mun, 'vDif', '0.00')
        _sub(g_ibs_mun, 'vDevTrib', '0.00')
        _sub(g_ibs_mun, 'vIBSMun', _d2(nfe.valor_ibs_mun))
        _sub(g_ibs, 'vIBS', _d2(nfe.valor_ibs))
        _sub(g_ibs, 'vCredPres', '0.00')
        _sub(g_ibs, 'vCredPresCondSus', '0.00')

        g_cbs = _sub(ibscbs_tot, 'gCBS')
        _sub(g_cbs, 'vDif', '0.00')
        _sub(g_cbs, 'vDevTrib', '0.00')
        _sub(g_cbs, 'vCBS', _d2(nfe.valor_cbs))
        _sub(g_cbs, 'vCredPres', '0.00')
        _sub(g_cbs, 'vCredPresCondSus', '0.00')

        _sub(total, 'vNFTot', _d2(nfe.valor_nf_tot or nfe.valor_total))

    # ===================== 6. transp =====================
    transp = _sub(inf_nfe, 'transp')
    _sub(transp, 'modFrete', '9' if is_nfce else str(nfe.modalidade_frete if nfe.modalidade_frete is not None else 9))
    if not is_nfce and nfe.transportadora_id:
        t = nfe.transportadora
        transporta = _sub(transp, 'transporta')
        doc_t = _digits(t.cpf_cnpj)
        if len(doc_t) == 11:
            _sub(transporta, 'CPF', doc_t)
        elif doc_t:
            _sub(transporta, 'CNPJ', doc_t[-14:].zfill(14))
        _sub(transporta, 'xNome', (t.nome or '')[:60])
        if t.rg_ie:
            _sub(transporta, 'IE', _digits(t.rg_ie))
        end_t = _get_endereco(t)
        if end_t:
            _sub(transporta, 'xEnder', f'{end_t.logradouro}, {end_t.numero} - {end_t.bairro}'[:60])
            _sub(transporta, 'xMun', end_t.cidade.nome[:60])
            _sub(transporta, 'UF', end_t.cidade.estado.uf.upper())

    if not is_nfce and (nfe.volumes or nfe.peso_bruto or nfe.peso_liquido):
        vol = _sub(transp, 'vol')
        if nfe.volumes:
            _sub(vol, 'qVol', str(int(nfe.volumes)))
        if nfe.especie:
            _sub(vol, 'esp', nfe.especie[:60])
        if nfe.peso_liquido:
            _sub(vol, 'pesoL', f'{Decimal(str(nfe.peso_liquido)):.3f}')
        if nfe.peso_bruto:
            _sub(vol, 'pesoB', f'{Decimal(str(nfe.peso_bruto)):.3f}')

    # ===================== 7. cobr (Duplicatas NF-e) =====================
    duplicatas = list(nfe.duplicatas.all()) if not is_nfce and hasattr(nfe, 'duplicatas') else []
    if duplicatas:
        cobr = _sub(inf_nfe, 'cobr')
        fat = _sub(cobr, 'fat')
        _sub(fat, 'nFat', str(nfe.numero))
        _sub(fat, 'vOrig', _d2(nfe.valor_total + nfe.valor_desconto))
        _sub(fat, 'vDesc', _d2(nfe.valor_desconto))
        _sub(fat, 'vLiq', _d2(nfe.valor_total))
        for idx, dup in enumerate(duplicatas, 1):
            d_el = _sub(cobr, 'dup')
            _sub(d_el, 'nDup', (dup.numero or f'{idx:03d}')[:60])
            _sub(d_el, 'dVenc', dup.data_vencimento.strftime('%Y-%m-%d'))
            _sub(d_el, 'vDup', _d2(dup.valor))

    # ===================== 8. pag =====================
    pag = _sub(inf_nfe, 'pag')
    pagamentos = list(nfe.pagamentos.all())
    if not pagamentos:
        det_pag = _sub(pag, 'detPag')
        _sub(det_pag, 'indPag', '0')
        _sub(det_pag, 'tPag', '01' if (nfe.valor_total or 0) > 0 else '90')
        _sub(det_pag, 'vPag', _d2(nfe.valor_total))
    else:
        for pgto in pagamentos:
            det_pag = _sub(pag, 'detPag')
            _sub(det_pag, 'indPag', str(pgto.ind_pag or '0'))
            t_pag = str(pgto.forma_pagamento).zfill(2)
            _sub(det_pag, 'tPag', t_pag)
            if t_pag == '99':
                _sub(det_pag, 'xPag', (pgto.descricao_pagamento or 'Outros meios de pagamento')[:60])
            _sub(det_pag, 'vPag', _d2(pgto.valor))
            if t_pag in ('03', '04', '17', '20') and pgto.tp_integra in ('1', '2'):
                card = _sub(det_pag, 'card')
                _sub(card, 'tpIntegra', pgto.tp_integra)
                if pgto.cnpj_intermediador:
                    _sub(card, 'CNPJ', _fmt_cnpj(pgto.cnpj_intermediador))
                if pgto.bandeira and len(_digits(pgto.bandeira)) == 2:
                    _sub(card, 'tBand', _digits(pgto.bandeira))
                if pgto.codigo_autorizacao:
                    _sub(card, 'cAut', pgto.codigo_autorizacao[:20])
        if Decimal(str(nfe.valor_troco or 0)) > 0:
            _sub(pag, 'vTroco', _d2(nfe.valor_troco))

    # ===================== 9. infAdic =====================
    if nfe.informacoes_adicionais:
        inf_adic = _sub(inf_nfe, 'infAdic')
        _sub(inf_adic, 'infCpl', nfe.informacoes_adicionais.strip()[:5000])

    # ===================== 10. infRespTec (PR exige CSRT quando enviado) =====================
    if empresa.resp_tec_cnpj and empresa.resp_tec_csrt and empresa.resp_tec_csrt_id:
        resp_tec = _sub(inf_nfe, 'infRespTec')
        _sub(resp_tec, 'CNPJ', _fmt_cnpj(empresa.resp_tec_cnpj))
        _sub(resp_tec, 'xContato', (empresa.resp_tec_contato or 'Suporte Tecnico')[:60])
        _sub(resp_tec, 'email', (empresa.resp_tec_email or 'suporte@empresa.com')[:60])
        _sub(resp_tec, 'fone', _fmt_fone(empresa.resp_tec_fone) or '4100000000')
        csrt_data = (empresa.resp_tec_csrt.strip() + nfe.chave_acesso).encode('utf-8')
        hash_csrt = base64.b64encode(hashlib.sha1(csrt_data).digest()).decode('ascii')
        _sub(resp_tec, 'idCSRT', str(empresa.resp_tec_csrt_id).zfill(2)[:2])
        _sub(resp_tec, 'hashCSRT', hash_csrt)

    # ===================== 11. infNFeSupl (NFC-e 65) =====================
    if is_nfce and incluir_supl_nfce:
        url_qr, url_chave = gerar_url_qrcode_nfce(nfe, digest_value_b64=digest_value_b64)
        supl = _sub(root, 'infNFeSupl')
        qr_el = _sub(supl, 'qrCode')
        qr_el.text = etree.CDATA(url_qr)
        _sub(supl, 'urlChave', url_chave)

    return etree.tostring(root, pretty_print=False, xml_declaration=False, encoding='UTF-8')
