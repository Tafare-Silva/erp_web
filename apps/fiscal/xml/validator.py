"""
Validador XSD local para documentos fiscais eletrônicos (NF-e / NFC-e v4.00 + NT 2025.002 / PL_010i).
"""

from functools import lru_cache
from pathlib import Path
from lxml import etree

SCHEMAS_DIR = Path(__file__).resolve().parent / 'schemas' / 'PL_010i'

SCHEMA_MAP = {
    'nfe': 'nfe_v4.00.xsd',
    'enviNFe': 'enviNFe_v4.00.xsd',
    'procNFe': 'procNFe_v4.00.xsd',
    'inutNFe': 'inutNFe_v4.00.xsd',
    'consSitNFe': 'consSitNFe_v4.00.xsd',
    'consStatServ': 'consStatServ_v4.00.xsd',
    'consReciNFe': 'consReciNFe_v4.00.xsd',
    'envEvento': 'envEvento_v1.00.xsd',
    'envEventoCancNFe': 'envEventoCancNFe_v1.00.xsd',
    'envCCe': 'envCCe_v1.00.xsd',
}


class XSDValidationError(ValueError):
    """Erro levantado quando um XML não adere ao schema XSD oficial."""

    def __init__(self, message: str, errors: list[str] | None = None):
        super().__init__(message)
        self.errors = errors or []


@lru_cache(maxsize=16)
def _carregar_schema(tipo: str) -> etree.XMLSchema:
    filename = SCHEMA_MAP.get(tipo)
    if not filename:
        raise ValueError(f'Tipo de schema desconhecido: "{tipo}". Disponíveis: {sorted(SCHEMA_MAP)}')
    xsd_path = SCHEMAS_DIR / filename
    if not xsd_path.exists():
        raise FileNotFoundError(f'Schema XSD não encontrado: {xsd_path}')
    doc = etree.parse(str(xsd_path))
    return etree.XMLSchema(doc)


def validar_xml(xml_data: bytes | str, tipo: str = 'nfe') -> bool:
    """
    Valida um XML contra o schema XSD oficial da SEFAZ (PL_010i).
    Retorna True se válido; caso contrário, levanta XSDValidationError com todos os erros detalhados.
    """
    if isinstance(xml_data, str):
        xml_bytes = xml_data.encode('utf-8')
    else:
        xml_bytes = xml_data

    try:
        doc = etree.fromstring(xml_bytes)
    except etree.XMLSyntaxError as exc:
        raise XSDValidationError(f'XML malformado: {exc}', [str(exc)]) from exc

    schema = _carregar_schema(tipo)
    if schema.validate(doc):
        return True

    erros = [f'Linha {e.line}: {e.message}' for e in schema.error_log]
    resumo = '; '.join(erros[:5])
    if len(erros) > 5:
        resumo += f' (+{len(erros) - 5} erro(s))'
    raise XSDValidationError(f'Falha na validação XSD ({tipo}): {resumo}', erros)
