"""
Signals automáticos de Log de Auditoria para logins e alterações nos modelos principais do ERP.
"""

from django.contrib.auth.signals import user_logged_in
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from .security_audit import registrar_auditoria

MODELOS_AUDITADOS = {
    'Produto': 'Produtos',
    'Pessoa': 'Clientes / Fornecedores',
    'MovimentacaoEstoque': 'Movimentações / Vendas / Entradas',
    'TituloFinanceiro': 'Financeiro (Títulos)',
    'DespesaFixa': 'Financeiro (Despesas Fixas)',
    'ContaBancaria': 'Financeiro (Bancos)',
    'BoletoBancario': 'Financeiro (Boletos)',
    'OrdemServico': 'Ordens de Serviço',
    'Orcamento': 'Orçamentos',
    'PedidoVenda': 'Pedidos de Venda',
    'NFe': 'Fiscal (NF-e / NFC-e)',
    'NFSe': 'Fiscal (NFS-e)',
    'Empresa': 'Configurações',
    'PerfilAcesso': 'Segurança',
    'UsuarioPerfil': 'Segurança',
}


@receiver(user_logged_in)
def _auditar_login(sender, request, user, **kwargs):
    xff = request.META.get('HTTP_X_FORWARDED_FOR') if request else None
    ip = xff.split(',')[0].strip() if xff else (request.META.get('REMOTE_ADDR') if request else None)
    registrar_auditoria(
        acao='LOGIN',
        modulo='Autenticação',
        modelo='User',
        objeto_id=user.pk,
        descricao=f'Usuário "{user.username}" entrou no sistema.',
        usuario=user,
        ip=ip,
    )


@receiver(post_save)
def _auditar_save(sender, instance, created, **kwargs):
    nome_modelo = sender.__name__
    if nome_modelo not in MODELOS_AUDITADOS:
        return
    modulo = MODELOS_AUDITADOS[nome_modelo]
    acao = 'CRIACAO' if created else 'EDICAO'
    # Classifica ações específicas pelo status
    status = getattr(instance, 'status', None) or getattr(instance, 'situacao', None)
    if not created and status in ('CANCELADO', 'CANCELADA'):
        acao = 'CANCELAMENTO'
    elif not created and nome_modelo == 'TituloFinanceiro' and status == 'PAGO':
        acao = 'BAIXA'
    elif not created and nome_modelo in ('NFe', 'NFSe') and status == 'AUTORIZADO':
        acao = 'TRANSMISSAO'

    registrar_auditoria(
        acao=acao,
        modulo=modulo,
        modelo=nome_modelo,
        objeto_id=getattr(instance, 'pk', ''),
        descricao=f'{nome_modelo} {"criado" if created else "atualizado"}: {str(instance)[:160]}',
        dados={'status': str(status)} if status else None,
    )


@receiver(post_delete)
def _auditar_delete(sender, instance, **kwargs):
    nome_modelo = sender.__name__
    if nome_modelo not in MODELOS_AUDITADOS:
        return
    modulo = MODELOS_AUDITADOS[nome_modelo]
    registrar_auditoria(
        acao='EXCLUSAO',
        modulo=modulo,
        modelo=nome_modelo,
        objeto_id=getattr(instance, 'pk', ''),
        descricao=f'{nome_modelo} excluído: {str(instance)[:160]}',
    )
