"""
Mapa centralizado de endpoints WebServices SEFAZ (NF-e 55 e NFC-e 65) e URLs de QR Code/Consulta NFC-e.
Foco prioritário na SEFAZ-PR, com estrutura extensível para SP, RS, MG, BA, AM, GO, PE, MT, MS e SVRS.
"""

UF_PARA_CODIGO = {
    'RO': '11', 'AC': '12', 'AM': '13', 'RR': '14', 'PA': '15', 'AP': '16',
    'TO': '17', 'MA': '21', 'PI': '22', 'CE': '23', 'RN': '24', 'PB': '25',
    'PE': '26', 'AL': '27', 'SE': '28', 'BA': '29', 'MG': '31', 'ES': '32',
    'RJ': '33', 'SP': '35', 'PR': '41', 'SC': '42', 'RS': '43', 'MS': '50',
    'MT': '51', 'GO': '52', 'DF': '53',
}

SOAP_NS = {
    'nfeAutorizacaoLote': 'http://www.portalfiscal.inf.br/nfe/wsdl/NFeAutorizacao4',
    'nfeRetAutorizacaoLote': 'http://www.portalfiscal.inf.br/nfe/wsdl/NFeRetAutorizacao4',
    'nfeConsultaNF': 'http://www.portalfiscal.inf.br/nfe/wsdl/NFeConsultaProtocolo4',
    'nfeStatusServicoNF': 'http://www.portalfiscal.inf.br/nfe/wsdl/NFeStatusServico4',
    'nfeRecepcaoEvento': 'http://www.portalfiscal.inf.br/nfe/wsdl/NFeRecepcaoEvento4',
    'nfeInutilizacaoNF': 'http://www.portalfiscal.inf.br/nfe/wsdl/NFeInutilizacao4',
}

SEFAZ_NFE_POR_UF = {
    'DEFAULT': {
        'H': {
            'autorizacao': 'https://nfe-homologacao.svrs.rs.gov.br/ws/NfeAutorizacao/NFeAutorizacao4.asmx',
            'retorno': 'https://nfe-homologacao.svrs.rs.gov.br/ws/NfeRetAutorizacao/NFeRetAutorizacao4.asmx',
            'consulta': 'https://nfe-homologacao.svrs.rs.gov.br/ws/NfeConsulta/NfeConsulta4.asmx',
            'evento': 'https://nfe-homologacao.svrs.rs.gov.br/ws/recepcaoevento/recepcaoevento4.asmx',
            'status': 'https://nfe-homologacao.svrs.rs.gov.br/ws/NfeStatusServico/NfeStatusServico4.asmx',
            'inutilizacao': 'https://nfe-homologacao.svrs.rs.gov.br/ws/nfeinutilizacao/nfeinutilizacao4.asmx',
        },
        'P': {
            'autorizacao': 'https://nfe.svrs.rs.gov.br/ws/NfeAutorizacao/NFeAutorizacao4.asmx',
            'retorno': 'https://nfe.svrs.rs.gov.br/ws/NfeRetAutorizacao/NFeRetAutorizacao4.asmx',
            'consulta': 'https://nfe.svrs.rs.gov.br/ws/NfeConsulta/NfeConsulta4.asmx',
            'evento': 'https://nfe.svrs.rs.gov.br/ws/recepcaoevento/recepcaoevento4.asmx',
            'status': 'https://nfe.svrs.rs.gov.br/ws/NfeStatusServico/NfeStatusServico4.asmx',
            'inutilizacao': 'https://nfe.svrs.rs.gov.br/ws/nfeinutilizacao/nfeinutilizacao4.asmx',
        },
    },
    'PR': {
        'H': {
            'autorizacao': 'https://homologacao.nfe.sefa.pr.gov.br/nfe/NFeAutorizacao4',
            'retorno': 'https://homologacao.nfe.sefa.pr.gov.br/nfe/NFeRetAutorizacao4',
            'consulta': 'https://homologacao.nfe.sefa.pr.gov.br/nfe/NFeConsultaProtocolo4',
            'evento': 'https://homologacao.nfe.sefa.pr.gov.br/nfe/NFeRecepcaoEvento4',
            'status': 'https://homologacao.nfe.sefa.pr.gov.br/nfe/NFeStatusServico4',
            'inutilizacao': 'https://homologacao.nfe.sefa.pr.gov.br/nfe/NFeInutilizacao4',
        },
        'P': {
            'autorizacao': 'https://nfe.sefa.pr.gov.br/nfe/NFeAutorizacao4',
            'retorno': 'https://nfe.sefa.pr.gov.br/nfe/NFeRetAutorizacao4',
            'consulta': 'https://nfe.sefa.pr.gov.br/nfe/NFeConsultaProtocolo4',
            'evento': 'https://nfe.sefa.pr.gov.br/nfe/NFeRecepcaoEvento4',
            'status': 'https://nfe.sefa.pr.gov.br/nfe/NFeStatusServico4',
            'inutilizacao': 'https://nfe.sefa.pr.gov.br/nfe/NFeInutilizacao4',
        },
    },
    'SP': {
        'H': {
            'autorizacao': 'https://homologacao.nfe.fazenda.sp.gov.br/ws/nfeautorizacao4.asmx',
            'retorno': 'https://homologacao.nfe.fazenda.sp.gov.br/ws/nferetautorizacao4.asmx',
            'consulta': 'https://homologacao.nfe.fazenda.sp.gov.br/ws/nfeconsultaprotocolo4.asmx',
            'evento': 'https://homologacao.nfe.fazenda.sp.gov.br/ws/nferecepcaoevento4.asmx',
            'status': 'https://homologacao.nfe.fazenda.sp.gov.br/ws/nfestatusservico4.asmx',
            'inutilizacao': 'https://homologacao.nfe.fazenda.sp.gov.br/ws/nfeinutilizacao4.asmx',
        },
        'P': {
            'autorizacao': 'https://nfe.fazenda.sp.gov.br/ws/nfeautorizacao4.asmx',
            'retorno': 'https://nfe.fazenda.sp.gov.br/ws/nferetautorizacao4.asmx',
            'consulta': 'https://nfe.fazenda.sp.gov.br/ws/nfeconsultaprotocolo4.asmx',
            'evento': 'https://nfe.fazenda.sp.gov.br/ws/nferecepcaoevento4.asmx',
            'status': 'https://nfe.fazenda.sp.gov.br/ws/nfestatusservico4.asmx',
            'inutilizacao': 'https://nfe.fazenda.sp.gov.br/ws/nfeinutilizacao4.asmx',
        },
    },
    'RS': {
        'H': {
            'autorizacao': 'https://nfe-homologacao.sefazrs.rs.gov.br/ws/NfeAutorizacao/NFeAutorizacao4.asmx',
            'retorno': 'https://nfe-homologacao.sefazrs.rs.gov.br/ws/NfeRetAutorizacao/NFeRetAutorizacao4.asmx',
            'consulta': 'https://nfe-homologacao.sefazrs.rs.gov.br/ws/NfeConsulta/NfeConsulta4.asmx',
            'evento': 'https://nfe-homologacao.sefazrs.rs.gov.br/ws/recepcaoevento/recepcaoevento4.asmx',
            'status': 'https://nfe-homologacao.sefazrs.rs.gov.br/ws/NfeStatusServico/NfeStatusServico4.asmx',
            'inutilizacao': 'https://nfe-homologacao.sefazrs.rs.gov.br/ws/nfeinutilizacao/nfeinutilizacao4.asmx',
        },
        'P': {
            'autorizacao': 'https://nfe.sefazrs.rs.gov.br/ws/NfeAutorizacao/NFeAutorizacao4.asmx',
            'retorno': 'https://nfe.sefazrs.rs.gov.br/ws/NfeRetAutorizacao/NFeRetAutorizacao4.asmx',
            'consulta': 'https://nfe.sefazrs.rs.gov.br/ws/NfeConsulta/NfeConsulta4.asmx',
            'evento': 'https://nfe.sefazrs.rs.gov.br/ws/recepcaoevento/recepcaoevento4.asmx',
            'status': 'https://nfe.sefazrs.rs.gov.br/ws/NfeStatusServico/NfeStatusServico4.asmx',
            'inutilizacao': 'https://nfe.sefazrs.rs.gov.br/ws/nfeinutilizacao/nfeinutilizacao4.asmx',
        },
    },
}

SEFAZ_NFCE_POR_UF = {
    'DEFAULT': {
        'H': {
            'autorizacao': 'https://nfce-homologacao.svrs.rs.gov.br/ws/NfeAutorizacao/NFeAutorizacao4.asmx',
            'retorno': 'https://nfce-homologacao.svrs.rs.gov.br/ws/NfeRetAutorizacao/NFeRetAutorizacao4.asmx',
            'consulta': 'https://nfce-homologacao.svrs.rs.gov.br/ws/NfeConsulta/NfeConsulta4.asmx',
            'evento': 'https://nfce-homologacao.svrs.rs.gov.br/ws/recepcaoevento/recepcaoevento4.asmx',
            'status': 'https://nfce-homologacao.svrs.rs.gov.br/ws/NfeStatusServico/NfeStatusServico4.asmx',
            'inutilizacao': 'https://nfce-homologacao.svrs.rs.gov.br/ws/nfeinutilizacao/nfeinutilizacao4.asmx',
        },
        'P': {
            'autorizacao': 'https://nfce.svrs.rs.gov.br/ws/NfeAutorizacao/NFeAutorizacao4.asmx',
            'retorno': 'https://nfce.svrs.rs.gov.br/ws/NfeRetAutorizacao/NFeRetAutorizacao4.asmx',
            'consulta': 'https://nfce.svrs.rs.gov.br/ws/NfeConsulta/NfeConsulta4.asmx',
            'evento': 'https://nfce.svrs.rs.gov.br/ws/recepcaoevento/recepcaoevento4.asmx',
            'status': 'https://nfce.svrs.rs.gov.br/ws/NfeStatusServico/NfeStatusServico4.asmx',
            'inutilizacao': 'https://nfce.svrs.rs.gov.br/ws/nfeinutilizacao/nfeinutilizacao4.asmx',
        },
    },
    'PR': {
        'H': {
            'autorizacao': 'https://homologacao.nfce.sefa.pr.gov.br/nfce/NFeAutorizacao4',
            'retorno': 'https://homologacao.nfce.sefa.pr.gov.br/nfce/NFeRetAutorizacao4',
            'consulta': 'https://homologacao.nfce.sefa.pr.gov.br/nfce/NFeConsultaProtocolo4',
            'evento': 'https://homologacao.nfce.sefa.pr.gov.br/nfce/NFeRecepcaoEvento4',
            'status': 'https://homologacao.nfce.sefa.pr.gov.br/nfce/NFeStatusServico4',
            'inutilizacao': 'https://homologacao.nfce.sefa.pr.gov.br/nfce/NFeInutilizacao4',
        },
        'P': {
            'autorizacao': 'https://nfce.sefa.pr.gov.br/nfce/NFeAutorizacao4',
            'retorno': 'https://nfce.sefa.pr.gov.br/nfce/NFeRetAutorizacao4',
            'consulta': 'https://nfce.sefa.pr.gov.br/nfce/NFeConsultaProtocolo4',
            'evento': 'https://nfce.sefa.pr.gov.br/nfce/NFeRecepcaoEvento4',
            'status': 'https://nfce.sefa.pr.gov.br/nfce/NFeStatusServico4',
            'inutilizacao': 'https://nfce.sefa.pr.gov.br/nfce/NFeInutilizacao4',
        },
    },
    'SP': {
        'H': {
            'autorizacao': 'https://homologacao.nfce.fazenda.sp.gov.br/ws/NFeAutorizacao4.asmx',
            'retorno': 'https://homologacao.nfce.fazenda.sp.gov.br/ws/NFeRetAutorizacao4.asmx',
            'consulta': 'https://homologacao.nfce.fazenda.sp.gov.br/ws/NFeConsultaProtocolo4.asmx',
            'evento': 'https://homologacao.nfce.fazenda.sp.gov.br/ws/NFeRecepcaoEvento4.asmx',
            'status': 'https://homologacao.nfce.fazenda.sp.gov.br/ws/NFeStatusServico4.asmx',
            'inutilizacao': 'https://homologacao.nfce.fazenda.sp.gov.br/ws/NFeInutilizacao4.asmx',
        },
        'P': {
            'autorizacao': 'https://nfce.fazenda.sp.gov.br/ws/NFeAutorizacao4.asmx',
            'retorno': 'https://nfce.fazenda.sp.gov.br/ws/NFeRetAutorizacao4.asmx',
            'consulta': 'https://nfce.fazenda.sp.gov.br/ws/NFeConsultaProtocolo4.asmx',
            'evento': 'https://nfce.fazenda.sp.gov.br/ws/NFeRecepcaoEvento4.asmx',
            'status': 'https://nfce.fazenda.sp.gov.br/ws/NFeStatusServico4.asmx',
            'inutilizacao': 'https://nfce.fazenda.sp.gov.br/ws/NFeInutilizacao4.asmx',
        },
    },
}

NFCE_QRCODE_URLS = {
    'PR': {
        'H': {
            'qrcode': 'http://www.fazenda.pr.gov.br/nfce/qrcode',
            'consulta': 'http://www.fazenda.pr.gov.br/nfce/consulta',
        },
        'P': {
            'qrcode': 'http://www.fazenda.pr.gov.br/nfce/qrcode',
            'consulta': 'http://www.fazenda.pr.gov.br/nfce/consulta',
        },
    },
    'SP': {
        'H': {
            'qrcode': 'https://www.homologacao.nfce.fazenda.sp.gov.br/qrcode',
            'consulta': 'https://www.homologacao.nfce.fazenda.sp.gov.br/consulta',
        },
        'P': {
            'qrcode': 'https://www.nfce.fazenda.sp.gov.br/qrcode',
            'consulta': 'https://www.nfce.fazenda.sp.gov.br/consulta',
        },
    },
}


def get_sefaz_urls(uf: str, ambiente: str = 'H', modelo: str = '55') -> dict:
    uf_norm = (uf or 'PR').upper()
    amb_norm = 'P' if str(ambiente).upper() in ('P', '1') else 'H'
    tabela = SEFAZ_NFCE_POR_UF if str(modelo) == '65' else SEFAZ_NFE_POR_UF
    por_uf = tabela.get(uf_norm) or tabela['DEFAULT']
    return por_uf.get(amb_norm, por_uf['H'])


def get_nfce_qrcode_urls(uf: str, ambiente: str = 'H') -> dict:
    uf_norm = (uf or 'PR').upper()
    amb_norm = 'P' if str(ambiente).upper() in ('P', '1') else 'H'
    por_uf = NFCE_QRCODE_URLS.get(uf_norm) or NFCE_QRCODE_URLS['PR']
    return por_uf.get(amb_norm, por_uf['H'])
