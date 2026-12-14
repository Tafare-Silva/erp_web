from apps.servicos.models import SequenciaDocumento


def proximo_numero(tipo, ano=None):
    return SequenciaDocumento.proximo_numero(tipo, ano=ano)
