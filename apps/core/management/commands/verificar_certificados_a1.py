"""
Comando agendado (diário): Verifica certificados digitais A1 vencendo em 30, 15 e 5 dias (ou vencidos)
e envia alerta por e-mail sem duplicidade no mesmo marco.
"""

from django.conf import settings
from django.core.mail import send_mail
from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.cadastros.models import Empresa
from apps.core.models import LogAutomacao
from apps.fiscal.models import CertificadoDigital


class Command(BaseCommand):
    help = 'Verifica vencimento de Certificados Digitais A1 (marcos 30, 15, 5 dias e vencido) e envia alerta.'

    def handle(self, *args, **options):
        hoje = timezone.localdate()
        alertas_enviados = 0

        for cert in CertificadoDigital.objects.filter(ativo=True).select_related('empresa__pessoa'):
            if not cert.validade_fim:
                continue
            dias = (cert.validade_fim - hoje).days
            if dias > 30:
                continue

            if dias < 0:
                marco = 'VENCIDO'
                assunto = f'[URGENTE] Certificado Digital A1 VENCIDO ({cert.cnpj})'
                corpo = (
                    f'O certificado digital A1 do CNPJ {cert.cnpj} venceu em '
                    f'{cert.validade_fim.strftime("%d/%m/%Y")} ({abs(dias)} dia(s) atrás). '
                    f'Renove e atualize no ERP para não interromper a emissão fiscal.'
                )
            elif dias <= 5:
                marco = '5D'
                assunto = f'[ALERTA 5 DIAS] Certificado A1 vence em {dias} dia(s) ({cert.cnpj})'
                corpo = (
                    f'O certificado digital A1 do CNPJ {cert.cnpj} vence em {dias} dia(s) '
                    f'({cert.validade_fim.strftime("%d/%m/%Y")}). Providencie a renovação urgente.'
                )
            elif dias <= 15:
                marco = '15D'
                assunto = f'[ALERTA 15 DIAS] Certificado A1 vence em {dias} dia(s) ({cert.cnpj})'
                corpo = (
                    f'O certificado digital A1 do CNPJ {cert.cnpj} vence em {dias} dia(s) '
                    f'({cert.validade_fim.strftime("%d/%m/%Y")}).'
                )
            else:
                marco = '30D'
                assunto = f'[AVISO 30 DIAS] Certificado A1 vence em {dias} dia(s) ({cert.cnpj})'
                corpo = (
                    f'O certificado digital A1 do CNPJ {cert.cnpj} vence em {dias} dia(s) '
                    f'({cert.validade_fim.strftime("%d/%m/%Y")}).'
                )

            chave_dedup = f'cert-{cert.pk}-{cert.validade_fim.isoformat()}-{marco}'
            if LogAutomacao.objects.filter(tipo='ALERTA_CERT_A1', chave_dedup=chave_dedup, sucesso=True).exists():
                continue

            emp = cert.empresa
            email_dest = ''
            if emp and emp.pessoa_id and emp.pessoa.email:
                email_dest = emp.pessoa.email.strip()
            if not email_dest:
                email_dest = getattr(settings, 'DEFAULT_FROM_EMAIL', '') or ''

            if email_dest:
                try:
                    send_mail(
                        subject=assunto,
                        message=corpo,
                        from_email=getattr(settings, 'DEFAULT_FROM_EMAIL', None) or 'nao-responda@erp.local',
                        recipient_list=[email_dest],
                        fail_silently=False,
                    )
                    LogAutomacao.objects.create(
                        tipo='ALERTA_CERT_A1',
                        chave_dedup=chave_dedup,
                        sucesso=True,
                        mensagem=f'Alerta {marco} enviado para {email_dest}: {assunto}',
                    )
                    alertas_enviados += 1
                    self.stdout.write(self.style.SUCCESS(f'Alerta {marco} enviado para {email_dest}.'))
                except Exception as exc:
                    LogAutomacao.objects.create(
                        tipo='ALERTA_CERT_A1',
                        chave_dedup=chave_dedup,
                        sucesso=False,
                        mensagem=f'Falha envio alerta {marco}: {exc}',
                    )
                    self.stderr.write(self.style.ERROR(f'Erro alerta {marco}: {exc}'))

        self.stdout.write(f'Verificação de certificados concluída: {alertas_enviados} alerta(s) enviado(s).')
