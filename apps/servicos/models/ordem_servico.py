from decimal import Decimal

from django.db import models
from django.utils import timezone

from apps.cadastros.models import (
    ItemMovimentacaoEstoque,
    LocalEstoque,
    Pessoa,
    Produto,
    ProdutoVariacao,
    TipoPagamento,
)

ZERO = Decimal('0.00')


class OrdemServico(models.Model):
    SITUACAO_CHOICES = [
        ('ABERTA', 'Aberta'),
        ('EM_ANALISE', 'Em orçamento'),
        ('AGUARDANDO_APROVACAO', 'Aguardando aprovação'),
        ('APROVADA', 'Aprovada'),
        ('EM_REPARO', 'Em execução'),
        ('NO_FORNECEDOR', 'No fornecedor'),
        ('CONCLUIDA', 'Concluída'),
        ('ENTREGUE', 'Entregue'),
        ('CANCELADA', 'Cancelada'),
    ]

    TIPO_CHOICES = [
        ('BALCAO', 'Do cliente (balcão)'),
        ('INTERNA', 'Do meu estoque (interna)'),
    ]

    EQUIPAMENTO_CHOICES = [
        ('VEICULO', 'Veículo'),
        ('EQUIPAMENTO', 'Equipamento'),
        ('OUTRO', 'Outro'),
    ]

    GARANTIA_CHOICES = [
        ('EM_GARANTIA', 'Em garantia'),
        ('FORA_GARANTIA', 'Fora da garantia'),
        ('SEM_INFORMACAO', 'Sem informação'),
    ]

    RESULTADO_CHOICES = [
        ('CONSERTADO', 'Consertado'),
        ('SEM_CONSERTO', 'Sem conserto'),
        ('RECUSADO', 'Recusado pelo cliente'),
        ('OUTRO', 'Outro'),
    ]

    CONDICAO_CHOICES = [
        ('AV', 'À Vista'),
        ('AP', 'À Prazo'),
    ]

    pk_chave = models.AutoField(primary_key=True, verbose_name='Código')
    numero = models.CharField(max_length=20, unique=True, editable=False, verbose_name='Número')
    tipo = models.CharField(max_length=10, choices=TIPO_CHOICES, default='BALCAO', verbose_name='Tipo de OS')
    pessoa = models.ForeignKey(
        Pessoa, on_delete=models.PROTECT, null=True, blank=True,
        related_name='ordens_servico', verbose_name='Cliente'
    )
    equipamento_tipo = models.CharField(
        max_length=15, choices=EQUIPAMENTO_CHOICES, default='EQUIPAMENTO', verbose_name='Tipo de equipamento'
    )
    veiculo = models.ForeignKey(
        'veiculos.Veiculo', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='ordens_servico', verbose_name='Veículo'
    )
    equipamento = models.ForeignKey(
        'servicos.Equipamento', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='ordens_servico', verbose_name='Equipamento'
    )
    produto = models.ForeignKey(
        Produto, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='ordens_servico', verbose_name='Produto (equipamento do estoque)'
    )
    numero_serie = models.CharField(max_length=120, blank=True, null=True, verbose_name='Número de série')
    marca = models.CharField(max_length=120, blank=True, null=True, verbose_name='Marca')
    modelo = models.CharField(max_length=120, blank=True, null=True, verbose_name='Modelo')
    placa = models.CharField(max_length=10, blank=True, default='', db_index=True, verbose_name='Placa')
    ano_veiculo = models.CharField(max_length=10, blank=True, default='', verbose_name='Ano')
    km_entrada = models.CharField(max_length=20, blank=True, default='', verbose_name='KM')
    acessorios = models.TextField(blank=True, null=True, verbose_name='Acessórios entregues')
    estado_visual = models.TextField(blank=True, null=True, verbose_name='Estado visual')
    valor_declarado = models.DecimalField(
        max_digits=14, decimal_places=2, default=0, verbose_name='Valor declarado do equipamento'
    )
    defeito_relatado = models.TextField(verbose_name='Defeito relatado')
    diagnostico = models.TextField(blank=True, null=True, verbose_name='Diagnóstico')
    solucao = models.TextField(blank=True, null=True, verbose_name='Solução')
    resultado = models.CharField(
        max_length=20, choices=RESULTADO_CHOICES, blank=True, null=True, verbose_name='Resultado'
    )
    garantia = models.CharField(
        max_length=20, choices=GARANTIA_CHOICES, default='SEM_INFORMACAO', verbose_name='Garantia'
    )
    garantia_ate = models.DateField(null=True, blank=True, verbose_name='Garantia até')
    data_abertura = models.DateTimeField(auto_now_add=True, verbose_name='Aberta em')
    data_previsao = models.DateField(null=True, blank=True, verbose_name='Previsão de entrega')
    data_conclusao = models.DateTimeField(null=True, blank=True, verbose_name='Concluída em')
    data_entrega = models.DateTimeField(null=True, blank=True, verbose_name='Entregue em')
    tecnico = models.ForeignKey(
        Pessoa, on_delete=models.PROTECT, null=True, blank=True,
        related_name='os_como_tecnico', limit_choices_to={'funcionario': True},
        verbose_name='Técnico'
    )
    vendedor = models.ForeignKey(
        Pessoa, on_delete=models.PROTECT, null=True, blank=True,
        related_name='os_como_vendedor', limit_choices_to={'vendedor': True},
        verbose_name='Vendedor'
    )
    forma_pagamento = models.ForeignKey(
        TipoPagamento, on_delete=models.PROTECT, null=True, blank=True,
        verbose_name='Forma de pagamento'
    )
    condicao_pagamento = models.CharField(
        max_length=2, choices=CONDICAO_CHOICES, default='AV', verbose_name='Condição de pagamento'
    )
    parcelas = models.PositiveIntegerField(default=1, verbose_name='Parcelas')
    primeiro_vencimento = models.DateField(null=True, blank=True, verbose_name='Primeiro vencimento')
    intervalo_dias = models.PositiveIntegerField(default=30, verbose_name='Intervalo entre parcelas (dias)')
    desconto_total = models.DecimalField(
        max_digits=14, decimal_places=2, default=0, verbose_name='Desconto no total'
    )
    acrescimo_total = models.DecimalField(
        max_digits=14, decimal_places=2, default=0, verbose_name='Acréscimo total'
    )
    frete = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Valor do frete')
    situacao = models.CharField(
        max_length=25, choices=SITUACAO_CHOICES, default='ABERTA', verbose_name='Situação'
    )
    aprovado_por = models.CharField(max_length=120, blank=True, null=True, verbose_name='Aprovado por')
    aprovado_em = models.DateTimeField(null=True, blank=True, verbose_name='Aprovado em')
    forma_aprovacao = models.CharField(max_length=120, blank=True, null=True, verbose_name='Forma de aprovação')
    cancelado_motivo = models.TextField(blank=True, null=True, verbose_name='Motivo do cancelamento')
    observacoes = models.TextField(blank=True, null=True, verbose_name='Observações')
    movimentacao_faturamento = models.ForeignKey(
        'cadastros.MovimentacaoEstoque', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='os_faturadas', verbose_name='Movimentação de Faturamento'
    )
    faturada_em = models.DateTimeField(null=True, blank=True, verbose_name='Faturada em')
    usuario_criacao = models.ForeignKey(
        'auth.User', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='ordens_servico_criadas', verbose_name='Usuário'
    )
    data_criacao = models.DateTimeField(auto_now_add=True, verbose_name='Criado em')
    data_alteracao = models.DateTimeField(auto_now=True, verbose_name='Alterado em')

    class Meta:
        db_table = 'servicos_ordem_servico'
        verbose_name = 'Ordem de Serviço'
        verbose_name_plural = 'Ordens de Serviço'
        ordering = ['-pk_chave']

    def __str__(self):
        return f'{self.numero} - {self.cliente_nome}'

    @property
    def cliente_nome(self):
        if self.pessoa_id:
            return self.pessoa.nome
        return 'Estoque interno'

    @property
    def equipamento_descricao(self):
        if self.equipamento_id:
            return self.equipamento.descricao
        if self.veiculo_id:
            return str(self.veiculo)
        if self.produto_id:
            return self.produto.nome
        partes = [self.marca, self.modelo]
        desc = ' '.join(p for p in partes if p)
        if self.placa:
            desc = f'{desc} ({self.placa.upper()})'.strip() if desc else self.placa.upper()
        return desc or (self.numero_serie or 'Equipamento')

    @property
    def equipamento_tipo_label(self):
        if self.equipamento_id:
            return self.equipamento.get_tipo_display()
        return self.get_equipamento_tipo_display()

    @property
    def equipamento_marca(self):
        if self.equipamento_id:
            return self.equipamento.marca or ''
        return self.marca or ''

    @property
    def equipamento_modelo(self):
        if self.equipamento_id:
            return self.equipamento.modelo or ''
        return self.modelo or ''

    @property
    def equipamento_numero_serie(self):
        if self.equipamento_id:
            return self.equipamento.numero_serie or ''
        return self.numero_serie or ''

    @property
    def subtotal(self):
        return sum((item.vr_total for item in self.itens.all()), ZERO)

    @property
    def total_cliente(self):
        total = sum(
            (item.valor_cliente for item in self.itens.all()),
            ZERO,
        )
        return (total + self.acrescimo_total + self.frete - self.desconto_total).quantize(Decimal('0.01'))

    @property
    def total_garantia(self):
        return sum(
            (item.vr_total for item in self.itens.all() if item.coberto_garantia),
            ZERO,
        ).quantize(Decimal('0.01'))

    @property
    def total_pecas(self):
        return sum((i.vr_total for i in self.itens.all() if i.tipo == 'PECA'), ZERO).quantize(Decimal('0.01'))

    @property
    def total_servicos(self):
        return sum((i.vr_total for i in self.itens.all() if i.tipo == 'SERVICO'), ZERO).quantize(Decimal('0.01'))

    @property
    def esta_faturada(self):
        return self.movimentacao_faturamento_id is not None

    @property
    def total_geral(self):
        return (self.total_cliente + self.total_garantia).quantize(Decimal('0.01'))

    @property
    def pode_cancelar(self):
        return self.situacao not in ('CONCLUIDA', 'ENTREGUE', 'CANCELADA')

    @property
    def pedido_confirmado(self):
        return hasattr(self, 'pedido') and self.pedido.situacao == 'CONFIRMADO'

    def registrar_evento(self, situacao_anterior, situacao_nova, descricao, usuario=None):
        return OrdemServicoEvento.objects.create(
            ordem_servico=self,
            situacao_anterior=situacao_anterior or '',
            situacao_nova=situacao_nova or '',
            descricao=descricao or '',
            usuario=usuario,
        )


class ItemOrdemServico(models.Model):
    TIPO_CHOICES = [
        ('SERVICO', 'Serviço (mão de obra)'),
        ('PECA', 'Peça'),
    ]

    ordem_servico = models.ForeignKey(
        OrdemServico, on_delete=models.CASCADE, related_name='itens', verbose_name='Ordem de Serviço'
    )
    tipo = models.CharField(max_length=10, choices=TIPO_CHOICES, default='PECA', verbose_name='Tipo')
    produto = models.ForeignKey(
        Produto, on_delete=models.PROTECT, null=True, blank=True,
        related_name='itens_ordem_servico', verbose_name='Produto'
    )
    servico_fiscal = models.ForeignKey(
        'fiscal.ServicoFiscal', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='itens_ordem_servico', verbose_name='Serviço Fiscal (NFS-e)'
    )
    variacao = models.ForeignKey(
        ProdutoVariacao, on_delete=models.PROTECT, null=True, blank=True,
        related_name='itens_ordem_servico', verbose_name='Variação'
    )
    descricao = models.CharField(max_length=255, verbose_name='Descrição')
    quantidade = models.DecimalField(max_digits=14, decimal_places=4, default=1, verbose_name='Quantidade')
    vr_unitario = models.DecimalField(max_digits=14, decimal_places=4, default=0, verbose_name='Valor unitário')
    vr_desconto = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Desconto')
    vr_total = models.DecimalField(max_digits=14, decimal_places=2, default=0, verbose_name='Total')
    coberto_garantia = models.BooleanField(default=False, verbose_name='Coberto pela garantia')
    local = models.ForeignKey(
        LocalEstoque, on_delete=models.PROTECT, null=True, blank=True,
        verbose_name='Local de estoque'
    )
    numero_serie_peca = models.CharField(
        max_length=120, blank=True, null=True, verbose_name='Número de série da peça'
    )
    estoque_baixado = models.BooleanField(default=False, verbose_name='Estoque baixado')
    data_baixa = models.DateField(null=True, blank=True, verbose_name='Data da baixa')
    item_movimentacao = models.ForeignKey(
        ItemMovimentacaoEstoque, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='itens_os', verbose_name='Item de movimentação'
    )
    ordem = models.PositiveIntegerField(default=0, verbose_name='Ordem')

    class Meta:
        db_table = 'servicos_item_ordem_servico'
        verbose_name = 'Item de Ordem de Serviço'
        verbose_name_plural = 'Itens de Ordem de Serviço'
        ordering = ['ordem', 'id']

    def __str__(self):
        return f'{self.descricao} ({self.quantidade})'

    @property
    def valor_cliente(self):
        if self.coberto_garantia:
            return ZERO
        return self.vr_total

    def save(self, *args, **kwargs):
        if self.produto_id:
            if not self.descricao:
                self.descricao = self.produto.nome
        if not self.vr_unitario and self.produto_id:
            if self.variacao_id and self.variacao.preco_venda is not None:
                self.vr_unitario = self.variacao.preco_venda
            else:
                self.vr_unitario = self.produto.preco_venda
        self.vr_total = (self.quantidade * self.vr_unitario - self.vr_desconto).quantize(Decimal('0.01'))
        super().save(*args, **kwargs)


class OrdemServicoEvento(models.Model):
    ordem_servico = models.ForeignKey(
        OrdemServico, on_delete=models.CASCADE, related_name='eventos', verbose_name='Ordem de Serviço'
    )
    situacao_anterior = models.CharField(max_length=25, blank=True, null=True, verbose_name='Situação anterior')
    situacao_nova = models.CharField(max_length=25, blank=True, null=True, verbose_name='Situação nova')
    descricao = models.TextField(blank=True, null=True, verbose_name='Descrição')
    usuario = models.ForeignKey(
        'auth.User', on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name='Usuário'
    )
    data = models.DateTimeField(auto_now_add=True, verbose_name='Data')

    class Meta:
        db_table = 'servicos_ordem_servico_evento'
        verbose_name = 'Evento de Ordem de Serviço'
        verbose_name_plural = 'Eventos de Ordem de Serviço'
        ordering = ['-data', '-id']

    def __str__(self):
        return f'{self.ordem_servico.numero}: {self.situacao_anterior} -> {self.situacao_nova}'


class OrdemServicoAnexo(models.Model):
    ordem_servico = models.ForeignKey(
        OrdemServico, on_delete=models.CASCADE, related_name='anexos', verbose_name='Ordem de Serviço'
    )
    arquivo = models.FileField(upload_to='servicos/os/%Y/%m/', verbose_name='Arquivo')
    nome = models.CharField(max_length=255, blank=True, null=True, verbose_name='Nome')
    tipo = models.CharField(max_length=100, blank=True, null=True, verbose_name='Tipo')
    usuario = models.ForeignKey(
        'auth.User', on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name='Usuário'
    )
    data = models.DateTimeField(auto_now_add=True, verbose_name='Data')

    class Meta:
        db_table = 'servicos_ordem_servico_anexo'
        verbose_name = 'Anexo de Ordem de Serviço'
        verbose_name_plural = 'Anexos de Ordem de Serviço'
        ordering = ['-data']

    def __str__(self):
        return self.nome or str(self.arquivo)
