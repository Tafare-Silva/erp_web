"""
Endpoints oficiais da NFS-e Padrão Nacional (SEFIN Nacional e ADN).
"""

SEFIN_BASE = {
    'H': 'https://sefin.producaorestrita.nfse.gov.br/SefinNacional',
    'P': 'https://sefin.nfse.gov.br/SefinNacional',
}

ADN_BASE = {
    'H': 'https://adn.producaorestrita.nfse.gov.br',
    'P': 'https://adn.nfse.gov.br',
}

PORTAL_CONSULTA = {
    'H': 'https://www.producaorestrita.nfse.gov.br/ConsultaPublica',
    'P': 'https://www.nfse.gov.br/ConsultaPublica',
}


def get_nfse_endpoints(ambiente: str = 'H') -> dict:
    amb = 'P' if str(ambiente).upper() in ('P', '1') else 'H'
    sefin = SEFIN_BASE[amb]
    adn = ADN_BASE[amb]
    return {
        'sefin_base': sefin,
        'adn_base': adn,
        'emitir': f'{sefin}/nfse',
        'consultar': f'{sefin}/nfse/{{chave}}',
        'evento': f'{sefin}/nfse/{{chave}}/eventos',
        'danfse': f'{adn}/danfse/{{chave}}',
        'parametros_convenio': f'{adn}/parametrizacao/{{c_mun}}/convenio',
        'parametros_aliquota': f'{adn}/parametrizacao/{{c_mun}}/{{c_trib_nac}}',
        'portal_consulta': PORTAL_CONSULTA[amb],
    }
