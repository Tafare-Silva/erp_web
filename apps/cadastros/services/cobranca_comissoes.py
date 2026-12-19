"""
Serviços de Régua de Cobrança (WhatsApp / E-mail) e
Cálculo de Comissões de Vendedores e Técnicos com fechamento no Contas a Pagar.
"""

from datetime import timedelta
from decimal import Decimal
from urllib.parse import quote

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from apps.cadastros.models import (
    BoletoBancario,
    Empresa,
    MovimentacaoEstoque,
    Pessoa,
    TituloFinanceiro,
)
from apps.core.security_audit import registrar_auditoria
from apps.core.views_portal import gerar_token_portal
from apps.servicos.models import OrdemServico


def _limpar_telefone_wa(pessoa) -> str:
    if not pessoa:
        return ''
    tel_raw = pessoa.celular_principal or pessoa.telefone_fixo or ''
    dig = ''.join(c for c in tel_raw if c.isdigit())
    if dig and not dig.startswith('55'):
        dig = f'55{dig}'
    return dig


def listar_regua_cobranca(request=None, dias_antecedencia: int = 3) -> dict:
    """
    Agrupa títulos a receber em aberto em 3 faixas da Régua de Cobrança:
    - 'vencendo_em_breve': vencimento nos próximos N dias (padrão 3)
    - 'vencendo_hoje': vencimento hoje
    - 'atrasados': vencimento anterior a hoje
    """
    hoje = timezone.localdate()
    limite_futuro = hoje + timedelta(days=max(1, int(dias_antecedencia or 3)))

    titulos = list(
        TituloFinanceiro.objects.filter(
            tipo='R',
            situacao__in=['ABERTO', 'ATRASADO', 'PARCIAL'],
            data_vencimento__lte=limite_futuro,
        )
        .select_related('pessoa')
        .order_by('data_vencimento', 'pk_chave')
    )

    titulos_ids = [t.pk_chave for t in titulos]
    mapa_boletos = {}
    if titulos_ids:
        for bol in BoletoBancario.objects.filter(
            titulo_financeiro_id__in=titulos_ids,
            status__in=['REGISTRADO', 'VENCIDO'],
        ).order_by('-pk_chave'):
            if bol.titulo_financeiro_id not in mapa_boletos:
                mapa_boletos[bol.titulo_financeiro_id] = bol

    emp = Empresa.objects.select_related('pessoa').first()
    nome_emp = (emp.nome_fantasia or emp.pessoa.nome) if emp else 'Nossa Empresa'

    faixas = {'atrasados': [], 'vencendo_hoje': [], 'vencendo_em_breve': []}
    totais = {'atrasados': Decimal('0'), 'vencendo_hoje': Decimal('0'), 'vencendo_em_breve': Decimal('0')}

    for t in titulos:
        bol = mapa_boletos.get(t.pk_chave)
        dias_diff = (t.data_vencimento - hoje).days
        link_boleto = ''
        if bol:
            path_bol = reverse('core:portal_boleto_pdf', args=[gerar_token_portal('boleto', bol.pk_chave)])
            link_boleto = request.build_absolute_uri(path_bol) if request else path_bol

        nome_cli = t.pessoa.nome if t.pessoa_id else 'Cliente'
        venc_fmt = t.data_vencimento.strftime('%d/%m/%Y')
        val_fmt = f'R$ {t.valor_saldo:.2f}'.replace('.', ',')

        if dias_diff < 0:
            faixa = 'atrasados'
            msg = (
                f'Olá {nome_cli}, tudo bem? Passando para lembrar da fatura '
                f'{t.numero_documento or t.pk_chave} no valor de {val_fmt}, vencida em {venc_fmt} '
                f'({abs(dias_diff)} dia(s) em atraso) com {nome_emp}.'
            )
        elif dias_diff == 0:
            faixa = 'vencendo_hoje'
            msg = (
                f'Olá {nome_cli}! Lembrando que sua fatura {t.numero_documento or t.pk_chave} '
                f'no valor de {val_fmt} vence hoje ({venc_fmt}) — {nome_emp}.'
            )
        else:
            faixa = 'vencendo_em_breve'
            msg = (
                f'Olá {nome_cli}! Sua fatura {t.numero_documento or t.pk_chave} '
                f'no valor de {val_fmt} vence em {venc_fmt} (em {dias_diff} dia(s)) — {nome_emp}.'
            )

        if bol and bol.linha_digitavel:
            msg += f'\nLinha digitável: {bol.linha_digitavel}'
        if bol and bol.pix_copia_cola:
            msg += f'\nPix Copia e Cola: {bol.pix_copia_cola}'
        if link_boleto:
            msg += f'\n2ª via PDF: {link_boleto}'

        tel_wa = _limpar_telefone_wa(t.pessoa)
        wa_url = f'https://wa.me/{tel_wa}?text={quote(msg)}' if tel_wa else f'https://wa.me/?text={quote(msg)}'

        faixas[faixa].append({
            'titulo': t,
            'boleto': bol,
            'dias_diff': dias_diff,
            'dias_atraso': abs(dias_diff) if dias_diff < 0 else 0,
            'mensagem': msg,
            'whatsapp_url': wa_url,
            'email': (t.pessoa.email or '').strip() if t.pessoa_id else '',
            'link_boleto': link_boleto,
        })
        totais[faixa] += t.valor_saldo or Decimal('0')

    return {
        'faixas': faixas,
        'totais': totais,
        'hoje': hoje,
        'dias_antecedencia': dias_antecedencia,
    }


def enviar_email_cobranca(titulo: TituloFinanceiro, mensagem: str) -> tuple[bool, str]:
    """Envia e-mail de cobrança para o cliente do título."""
    email_dest = (titulo.pessoa.email or '').strip() if titulo.pessoa_id else ''
    if not email_dest:
        return False, 'Cliente não possui e-mail cadastrado.'
    emp = Empresa.objects.select_related('pessoa').first()
    nome_emp = (emp.nome_fantasia or emp.pessoa.nome) if emp else 'Financeiro'
    remetente = getattr(settings, 'DEFAULT_FROM_EMAIL', None) or 'nao-responda@erp.local'
    try:
        send_mail(
            subject=f'Lembrete de Vencimento - {nome_emp} (Doc. {titulo.numero_documento or titulo.pk_chave})',
            message=mensagem,
            from_email=remetente,
            recipient_list=[email_dest],
            fail_silently=False,
        )
        registrar_auditoria(
            acao='EDICAO',
            modulo='FINANCEIRO',
            descricao=f'E-mail de cobrança enviado para {email_dest} (Título #{titulo.pk_chave}).',
            modelo='TituloFinanceiro',
            objeto_id=titulo.pk_chave,
        )
        return True, f'E-mail enviado para {email_dest}.'
    except Exception as exc:
        return False, f'Falha ao enviar e-mail: {exc}'


def calcular_comissoes_periodo(
    data_ini,
    data_fim,
    perc_venda: Decimal = Decimal('3.00'),
    perc_servico: Decimal = Decimal('10.00'),
) -> dict:
    """
    Calcula comissões de vendedores (Vendas + Peças) e técnicos (Serviços de OS)
    no período informado.
    """
    acumulado = {}

    def _get_slot(pessoa):
        if pessoa.pk not in acumulado:
            acumulado[pessoa.pk] = {
                'pessoa': pessoa,
                'qtd_vendas': 0,
                'total_vendas': Decimal('0.00'),
                'comissao_vendas': Decimal('0.00'),
                'qtd_os': 0,
                'total_servicos': Decimal('0.00'),
                'comissao_servicos': Decimal('0.00'),
                'total_comissao': Decimal('0.00'),
                'ja_lancado': False,
            }
        return acumulado[pessoa.pk]

    # 1. Vendas (MovimentacaoEstoque tipo VE)
    vendas = MovimentacaoEstoque.objects.filter(
        tipo_movimento='VE',
        vendedor__isnull=False,
        data__gte=data_ini,
        data__lte=data_fim,
    ).select_related('vendedor')

    for v in vendas:
        slot = _get_slot(v.vendedor)
        val_venda = abs(v.vr_total_liquido or Decimal('0.00'))
        slot['qtd_vendas'] += 1
        slot['total_vendas'] += val_venda
        com = (val_venda * perc_venda / Decimal('100')).quantize(Decimal('0.01'))
        slot['comissao_vendas'] += com

    # 2. Ordens de Serviço concluídas/entregues no período (Serviços -> Técnico)
    ordens = OrdemServico.objects.filter(
        situacao__in=['CONCLUIDA', 'ENTREGUE'],
        tecnico__isnull=False,
        data_abertura__date__gte=data_ini,
        data_abertura__date__lte=data_fim,
    ).select_related('tecnico')

    for os_obj in ordens:
        slot = _get_slot(os_obj.tecnico)
        val_serv = os_obj.total_servicos or Decimal('0.00')
        slot['qtd_os'] += 1
        slot['total_servicos'] += val_serv
        com = (val_serv * perc_servico / Decimal('100')).quantize(Decimal('0.01'))
        slot['comissao_servicos'] += com

    comp = data_fim.strftime('%m%Y')
    docs_existentes = set(
        TituloFinanceiro.objects.filter(
            tipo='P',
            numero_documento__startswith=f'COM-{comp}-',
        ).exclude(situacao='CANCELADO').values_list('numero_documento', flat=True)
    )

    linhas = []
    total_geral_comissoes = Decimal('0.00')
    for slot in acumulado.values():
        slot['total_comissao'] = (slot['comissao_vendas'] + slot['comissao_servicos']).quantize(Decimal('0.01'))
        doc_ref = f"COM-{comp}-{slot['pessoa'].pk}"
        slot['doc_ref'] = doc_ref
        slot['ja_lancado'] = doc_ref in docs_existentes
        total_geral_comissoes += slot['total_comissao']
        linhas.append(slot)

    linhas.sort(key=lambda x: x['total_comissao'], reverse=True)
    return {
        'linhas': linhas,
        'total_geral_comissoes': total_geral_comissoes,
        'data_ini': data_ini,
        'data_fim': data_fim,
        'perc_venda': perc_venda,
        'perc_servico': perc_servico,
    }


@transaction.atomic
def gerar_titulo_comissao_pagar(
    pessoa: Pessoa,
    valor: Decimal,
    doc_ref: str,
    data_vencimento,
    usuario=None,
) -> tuple[bool, str]:
    """Gera título no Contas a Pagar para fechamento de comissão, evitando duplicidade."""
    if valor <= 0:
        return False, 'Valor da comissão precisa ser maior que zero.'

    if TituloFinanceiro.objects.filter(tipo='P', numero_documento=doc_ref).exclude(situacao='CANCELADO').exists():
        return False, f'Comissão {doc_ref} já foi lançada no Contas a Pagar.'

    titulo = TituloFinanceiro.objects.create(
        tipo='P',
        pessoa=pessoa,
        numero_documento=doc_ref,
        data_emissao=timezone.localdate(),
        data_vencimento=data_vencimento,
        valor_documento=valor,
        valor_saldo=valor,
        situacao='ABERTO',
        usuario_criacao=usuario,
    )
    registrar_auditoria(
        acao='CRIACAO',
        modulo='FINANCEIRO',
        descricao=f'Comissão {doc_ref} gerada no Contas a Pagar para {pessoa.nome} (R$ {valor:.2f}).',
        modelo='TituloFinanceiro',
        objeto_id=titulo.pk_chave,
    )
    return True, f'Título {doc_ref} gerado no Contas a Pagar para {pessoa.nome} (R$ {valor:.2f}).'
