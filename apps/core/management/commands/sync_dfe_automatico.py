"""
Comando agendado (a cada 1 hora): Busca automática de NF-e Destinadas na SEFAZ (DistribuicaoDFe).
Respeita intervalo mínimo de 60 minutos por empresa para evitar cStat 656 (consumo indevido).
"""

from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.cadastros.models import Empresa
from apps.core.models import LogAutomacao
from apps.fiscal.models import ControleDistribuicaoDFe
from apps.fiscal.sefaz.distribuicao_dfe import consultar_distribuicao_dfe


class Command(BaseCommand):
    help = 'Sincroniza automaticamente NF-e destinadas na SEFAZ (DistribuicaoDFe) respeitando intervalo de 1h.'

    def add_arguments(self, parser):
        parser.add_argument('--forcar', action='store_true', help='Ignora o intervalo mínimo de 60 minutos.')

    def handle(self, *args, **options):
        forcar = options.get('forcar', False)
        agora = timezone.now()
        limite = agora - timedelta(minutes=60)
        consultadas = 0
        puladas = 0

        empresas = Empresa.objects.select_related('pessoa', 'certificado_digital').filter(
            certificado_digital__isnull=False,
            certificado_digital__ativo=True,
        )

        for emp in empresas:
            cert = emp.certificado_digital
            if cert.validade_fim and cert.validade_fim < timezone.localdate():
                puladas += 1
                continue

            ctrl = ControleDistribuicaoDFe.objects.filter(empresa=emp).first()
            if not forcar and ctrl and ctrl.ultima_consulta and ctrl.ultima_consulta > limite:
                puladas += 1
                continue

            try:
                res = consultar_distribuicao_dfe(emp)
                msg = f'Empresa {emp.pk}: cStat={res["c_stat"]} | +{res["novas"]} novas, {res["atualizadas"]} atualizadas.'
                LogAutomacao.objects.create(
                    tipo='SYNC_DFE',
                    chave_dedup=f'dfe-emp-{emp.pk}-{agora.strftime("%Y%m%d%H")}',
                    sucesso=True,
                    mensagem=msg,
                )
                self.stdout.write(self.style.SUCCESS(msg))
                consultadas += 1
            except Exception as exc:
                msg = f'Empresa {emp.pk}: erro DistribuicaoDFe: {exc}'
                LogAutomacao.objects.create(
                    tipo='SYNC_DFE',
                    chave_dedup=f'dfe-emp-{emp.pk}-{agora.strftime("%Y%m%d%H")}',
                    sucesso=False,
                    mensagem=msg,
                )
                self.stderr.write(self.style.ERROR(msg))

        self.stdout.write(f'Sync DF-e finalizado: {consultadas} consultada(s), {puladas} pulada(s).')
