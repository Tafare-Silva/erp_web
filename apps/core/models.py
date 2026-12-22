from decimal import Decimal
from django.contrib.auth.models import User
from django.db import models


class PerfilAcesso(models.Model):
    """
    Perfil de permissões por função (ex.: Administrador, Caixa/PDV, Vendedor, Técnico, Financeiro).
    """
    nome = models.CharField(max_length=80, unique=True, verbose_name='Nome do Perfil')
    descricao = models.CharField(max_length=255, blank=True, default='', verbose_name='Descrição')

    # Permissões por módulo
    pode_comercial = models.BooleanField(default=True, verbose_name='Comercial (PDV, Vendas, Orçamentos, Pedidos)')
    pode_os = models.BooleanField(default=True, verbose_name='Serviços (Ordens de Serviço)')
    pode_produtos_ver = models.BooleanField(default=True, verbose_name='Visualizar Produtos e Clientes')
    pode_produtos_editar = models.BooleanField(default=True, verbose_name='Cadastrar/Editar Produtos e Clientes')
    pode_ver_custo_lucro = models.BooleanField(default=True, verbose_name='Visualizar Custos, Margem e Lucratividade')
    pode_estoque = models.BooleanField(default=True, verbose_name='Estoque (Consulta, Movimentação, Locais)')
    pode_compras = models.BooleanField(default=True, verbose_name='Compras (Entrada de XML)')
    pode_financeiro = models.BooleanField(default=True, verbose_name='Financeiro (Contas, Bancos, Boletos, DRE)')
    pode_fiscal = models.BooleanField(default=True, verbose_name='Fiscal (NF-e, NFC-e, NFS-e, Pacote Contador)')
    pode_relatorios = models.BooleanField(default=True, verbose_name='Relatórios Gerenciais')
    pode_config_usuarios = models.BooleanField(default=False, verbose_name='Configurações, Usuários e Auditoria')

    # Limites operacionais
    pode_cancelar_excluir = models.BooleanField(default=True, verbose_name='Pode Cancelar, Estornar ou Excluir')
    desconto_maximo_percentual = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal('100.00'),
        verbose_name='Desconto Máximo (%)',
        help_text='Percentual máximo de desconto permitido em vendas/pedidos/OS (100% = sem limite).'
    )

    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'core_perfis_acesso'
        verbose_name = 'Perfil de Acesso'
        verbose_name_plural = 'Perfis de Acesso'
        ordering = ['nome']

    def __str__(self):
        return self.nome


class UsuarioPerfil(models.Model):
    """Vínculo entre um usuário Django e seu PerfilAcesso."""
    usuario = models.OneToOneField(
        User, on_delete=models.CASCADE,
        related_name='perfil_acesso_rel',
        verbose_name='Usuário'
    )
    perfil = models.ForeignKey(
        PerfilAcesso, on_delete=models.PROTECT,
        related_name='usuarios',
        verbose_name='Perfil de Acesso'
    )
    ativo = models.BooleanField(default=True, verbose_name='Ativo')
    atualizado_em = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'core_usuario_perfis'
        verbose_name = 'Perfil do Usuário'
        verbose_name_plural = 'Perfis dos Usuários'

    def __str__(self):
        return f'{self.usuario.username} ({self.perfil.nome})'


class LogAuditoria(models.Model):
    """Registro imutável de ações críticas e alterações de dados no ERP."""
    ACAO_CHOICES = [
        ('CRIACAO', 'Criação'),
        ('EDICAO', 'Edição'),
        ('EXCLUSAO', 'Exclusão'),
        ('CANCELAMENTO', 'Cancelamento / Estorno'),
        ('BAIXA', 'Baixa Financeira'),
        ('TRANSMISSAO', 'Transmissão Fiscal'),
        ('LOGIN', 'Login no Sistema'),
        ('ACESSO_NEGADO', 'Tentativa de Acesso Negado'),
    ]

    usuario = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='logs_auditoria', verbose_name='Usuário'
    )
    usuario_nome = models.CharField(max_length=150, blank=True, default='', verbose_name='Nome Usuário')
    acao = models.CharField(max_length=20, choices=ACAO_CHOICES, db_index=True, verbose_name='Ação')
    modulo = models.CharField(max_length=60, db_index=True, verbose_name='Módulo')
    modelo = models.CharField(max_length=80, blank=True, default='', verbose_name='Tabela / Modelo')
    objeto_id = models.CharField(max_length=60, blank=True, default='', verbose_name='ID Registro')
    descricao = models.TextField(verbose_name='Descrição')
    dados_json = models.TextField(blank=True, default='', verbose_name='Detalhes JSON')
    ip = models.GenericIPAddressField(null=True, blank=True, verbose_name='Endereço IP')
    criado_em = models.DateTimeField(auto_now_add=True, db_index=True, verbose_name='Data/Hora')

    class Meta:
        db_table = 'core_logs_auditoria'
        verbose_name = 'Log de Auditoria'
        verbose_name_plural = 'Logs de Auditoria'
        ordering = ['-criado_em', '-id']

    def __str__(self):
        return f'[{self.criado_em:%d/%m/%Y %H:%M}] {self.usuario_nome or "Sistema"} - {self.acao} ({self.modulo})'


class LogAutomacao(models.Model):
    """Registro de execuções e alertas das automações agendadas (evita duplicidade)."""
    TIPO_CHOICES = [
        ('SYNC_DFE', 'Busca Automática DF-e'),
        ('ALERTA_CERT_A1', 'Alerta Certificado A1'),
        ('REGUA_COBRANCA', 'Disparo Régua de Cobrança'),
    ]

    tipo = models.CharField(max_length=30, choices=TIPO_CHOICES, db_index=True)
    chave_dedup = models.CharField(max_length=120, db_index=True, blank=True, default='')
    sucesso = models.BooleanField(default=True)
    mensagem = models.TextField(blank=True, default='')
    criado_em = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = 'core_logs_automacao'
        verbose_name = 'Log de Automação'
        verbose_name_plural = 'Logs de Automação'
        ordering = ['-criado_em']

    def __str__(self):
        return f'{self.tipo} ({self.chave_dedup}) - {"OK" if self.sucesso else "ERRO"}'
