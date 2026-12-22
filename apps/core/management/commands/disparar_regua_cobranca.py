"""
Comando agendado (diário): Disparo automático da Régua de Cobrança (3 dias antes, hoje e atrasados)
por e-mail, evitando reenvio duplicado no mesmo dia.
"""

from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.cadastros.services.cobranca_comissoes import (
    enviar_email_cobranca,
    listar_regua_cobranca,
)
from apps.core.models import LogAutomacao


class Command(BaseCommand):
    help = 'Dispara automaticamente os lembretes da Régua de Cobrança por e-mail sem duplicidade no dia.'

    def add_arguments(self, parser):
        parser.add_argument('--dias', type=int, default=3, help='Dias de antecedência (padrão: 3).')

    def handle(self, *args, **options):
        dias = options.get('dias', 3)
        hoje = timezone.localdate()
        res = listar_regua_cobranca(request=None, dias_antecedencia=dias)

        enviados = 0
        pulados = 0
        erros = 0

        for faixa_nome, lista in res['faixas'].items():
            for item in lista:
                titulo = item['titulo']
                if not item['email']:
                    pulados += 1
                    continue

                chave_dedup = f'regua-tit-{titulo.pk_chave}-{hoje.isoformat()}'
                if LogAutomacao.objects.filter(tipo='REGUA_COBRANCA', chave_dedup=chave_dedup, sucesso=True).exists():
                    pulados += 1
                    continue

                ok, msg = enviar_email_cobranca(titulo, item['mensagem'])
                LogAutomacao.objects.create(
                    tipo='REGUA_COBRANCA',
                    chave_dedup=chave_dedup,
                    sucesso=ok,
                    mensagem=f'[{faixa_nome}] {msg}',
                )
                if ok:
                    enviados += 1
                else:
                    erros += 1

        self.stdout.write(
            self.style.SUCCESS(
                f'Régua de Cobrança concluída: {enviados} enviado(s), {pulados} pulado(s), {erros} erro(s).'
            )
        )
