from django.db import models
from .pessoa import Pessoa
from .financeiro import PlanoContas, CentroCusto
from .reservados import NCM, Cidade, DivisaoImpostosSaida
from .auxiliares import Marca, Divisao, Unidade
from .produto import LocalEstoque

class Empresa(models.Model):
    """
    Configurações e parâmetros da empresa licenciada.
    """
    # Relacionamento principal
    pessoa = models.OneToOneField(
        Pessoa,
        on_delete=models.PROTECT,
        primary_key=True,
        related_name='empresa_config',
        verbose_name='Pessoa/Empresa'
    )
    nome_fantasia = models.CharField(max_length=255, null=True, blank=True)
    telefone_principal = models.CharField(max_length=20, null=True, blank=True)
    nome_esquema = models.CharField(max_length=20, null=True, blank=True, help_text='Ex: marilia, bauru')
    
    # Imagem
    logo_fundo = models.ImageField(upload_to='empresa/logos/', null=True, blank=True)

    # Financeiro Padrão
    plano_contas_receita_venda = models.ForeignKey(
        PlanoContas, on_delete=models.PROTECT,
        related_name='empresas_receita_venda',
        verbose_name='Plano de Contas (Receita Venda)',
        null=True, blank=True
    )
    centro_custo_venda = models.ForeignKey(
        CentroCusto, on_delete=models.PROTECT,
        related_name='empresas_cc_venda',
        null=True, blank=True,
        verbose_name='Centro de Custo Venda'
    )
    centro_custo_compra = models.ForeignKey(
        CentroCusto, on_delete=models.PROTECT,
        related_name='empresas_cc_compra',
        null=True, blank=True,
        verbose_name='Centro de Custo Compra'
    )
    plano_contas_receita_compra = models.ForeignKey(
        PlanoContas, on_delete=models.PROTECT,
        related_name='empresas_receita_compra',
        null=True, blank=True,
        verbose_name='Plano de Contas (Receita Compra)'
    )
    
    # Juros e Multas
    juros_mes = models.DecimalField(max_digits=14, decimal_places=4, default=0)
    multa_por_atraso = models.DecimalField(max_digits=14, decimal_places=4, default=0)
    
    # Vendas
    dias_vencimento_padrao_orcamento = models.IntegerField(default=0)
    valor_frete_padrao = models.DecimalField(max_digits=14, decimal_places=4, default=0)
    nao_alterar_valor_frete_padrao = models.BooleanField(default=False)
    
    # NFe / Fiscais
    ncm_padrao = models.ForeignKey(
        NCM, on_delete=models.PROTECT, null=True, blank=True,
        verbose_name='NCM Padrão'
    )
    numero_serie_certificado_nfe = models.CharField(max_length=255, null=True, blank=True)
    senha_certificado_digital = models.CharField(max_length=255, null=True, blank=True)
    caminho_arquivos_xml = models.CharField(max_length=255, null=True, blank=True)
    uf_web_service_nfe = models.CharField(max_length=2, default='SP')
    ambiente_destino = models.CharField(
        max_length=1, 
        choices=[('H', 'Homologação'), ('P', 'Produção')],
        default='H'
    )
    crt_nfe = models.SmallIntegerField(
        choices=[
            (1, 'Simples Nacional'),
            (2, 'Simples Nacional - Excesso'),
            (3, 'Regime Normal'),
            (4, 'Simples Nacional - MEI'),
        ],
        null=True, blank=True
    )
    regime_tributacao_federal = models.IntegerField(
        choices=[(0, 'Simples Nacional'), (1, 'Lucro Presumido'), (2, 'Lucro Real')],
        default=0
    )
    iest = models.CharField(
        max_length=20, blank=True, default='',
        verbose_name='IE Substituto Tributário (IEST)'
    )
    aliquota_credito_sn = models.DecimalField(
        max_digits=5, decimal_places=2, default=0,
        verbose_name='Alíquota Crédito Simples Nacional (%)'
    )
    habilitar_reforma_tributaria = models.BooleanField(
        default=True,
        verbose_name='Habilitar Reforma Tributária (IBS/CBS/IS - NT 2025.002)'
    )

    # Certificado Digital vinculado
    certificado_digital = models.ForeignKey(
        'fiscal.CertificadoDigital', on_delete=models.SET_NULL,
        null=True, blank=True, related_name='empresa_vinculada',
        verbose_name='Certificado Digital Ativo'
    )

    # NFC-e (CSC)
    csc = models.CharField(
        max_length=36, blank=True,
        verbose_name='CSC (Código de Segurança do Contribuinte)',
        help_text='Código de Segurança do Contribuinte para emissão de NFC-e (fornecido pela SEFAZ)'
    )
    csc_id = models.CharField(
        max_length=6, blank=True,
        verbose_name='ID do CSC',
        help_text='Identificador do CSC para NFC-e'
    )

    # Série e numeração
    serie_nfe = models.IntegerField(default=1, verbose_name='Série NF-e')
    serie_nfce = models.IntegerField(default=1, verbose_name='Série NFC-e')
    ultimo_numero_nfe = models.IntegerField(default=0, verbose_name='Último Nº NF-e')
    ultimo_numero_nfce = models.IntegerField(default=0, verbose_name='Último Nº NFC-e')

    # NFS-e (Padrão Nacional — DPS)
    serie_dps = models.CharField(max_length=5, default='1', verbose_name='Série DPS (NFS-e)')
    ultimo_numero_dps = models.IntegerField(default=0, verbose_name='Último Nº DPS (NFS-e)')
    regime_especial_tributacao = models.CharField(
        max_length=2,
        choices=[
            ('0', '0 - Nenhum'),
            ('1', '1 - Ato Cooperado'),
            ('2', '2 - Estimativa'),
            ('3', '3 - Microempresa Municipal'),
            ('4', '4 - Notário ou Registrador'),
            ('5', '5 - Profissional Autônomo'),
            ('6', '6 - Sociedade de Profissionais'),
        ],
        default='0',
        verbose_name='Regime Especial Tributação (NFS-e)'
    )
    servico_fiscal_padrao = models.ForeignKey(
        'fiscal.ServicoFiscal', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='empresas_padrao', verbose_name='Serviço Fiscal Padrão (NFS-e)'
    )

    # CNAE
    cnae_fiscal = models.CharField(
        max_length=7, blank=True,
        verbose_name='CNAE Fiscal',
        help_text='Classificação Nacional de Atividades Econômicas (7 dígitos)'
    )

    # Cidade sede (para o emit da NF-e)
    cidade_sede = models.ForeignKey(
        Cidade, on_delete=models.PROTECT,
        null=True, blank=True,
        verbose_name='Município da Sede',
        help_text='Município da sede da empresa (para identificação do emitente na NF-e)'
    )
    
    # Configurações de PDV
    cliente_padrao = models.ForeignKey(
        Pessoa, on_delete=models.PROTECT,
        related_name='empresas_cliente_padrao',
        null=True, blank=True,
        verbose_name='Cliente Padrão (PDV)'
    )
    vendedor_padrao = models.ForeignKey(
        Pessoa, on_delete=models.PROTECT,
        related_name='empresas_vendedor_padrao',
        null=True, blank=True,
        verbose_name='Vendedor Padrão'
    )
    consumidor_final = models.ForeignKey(
        Pessoa, on_delete=models.PROTECT,
        related_name='empresas_consumidor_final',
        null=True, blank=True,
        verbose_name='Pessoa Consumidor Final'
    )
    bloquear_crediario_consumidor = models.BooleanField(
        default=False,
        verbose_name='Bloquear crediário para consumidor',
        help_text='Impede venda a prazo/crediário quando nenhum cliente identificado for informado.'
    )

    # Responsável Técnico (NF-e)
    resp_tec_cnpj = models.CharField(
        max_length=18, blank=True,
        verbose_name='CNPJ do Responsável Técnico',
        help_text='CNPJ da empresa de software (desenvolvedora do sistema)'
    )
    resp_tec_contato = models.CharField(
        max_length=60, blank=True,
        verbose_name='Contato do Responsável Técnico',
        help_text='Nome da pessoa de contato'
    )
    resp_tec_email = models.EmailField(
        max_length=60, blank=True,
        verbose_name='Email do Responsável Técnico'
    )
    resp_tec_fone = models.CharField(
        max_length=20, blank=True,
        verbose_name='Telefone do Responsável Técnico'
    )
    resp_tec_csrt = models.CharField(
        max_length=32, blank=True,
        verbose_name='CSRT',
        help_text='Código de Segurança do Responsável Técnico (32 caracteres hexadecimais)'
    )
    resp_tec_csrt_id = models.CharField(
        max_length=6, blank=True,
        verbose_name='ID do CSRT',
        help_text='Identificador do CSRT'
    )

    PROVEDOR_FISCAL_CHOICES = [
        ('SEFAZ_DIRETO', 'Motor Próprio (SEFAZ Direto)'),
        ('SPEDY', 'Spedy API (Software House)'),
    ]
    provedor_fiscal = models.CharField(
        max_length=20,
        choices=PROVEDOR_FISCAL_CHOICES,
        default='SEFAZ_DIRETO',
        verbose_name='Provedor de Emissão NF-e/NFC-e',
        help_text='Motor Próprio transmite direto para a SEFAZ; Spedy API usa a Spedy como Software House.'
    )
    spedy_api_key = models.CharField(
        max_length=255, blank=True, default='',
        verbose_name='Spedy API Key (X-Api-Key)',
        help_text='Chave de API da Spedy (Sandbox em Homologação ou Produção conforme Ambiente de Destino).'
    )
    
    # Estoque
    configuracao_estoque_negativo = models.SmallIntegerField(
        choices=[(1, 'Permitir'), (2, 'Bloquear'), (3, 'Controlar por Divisão')],
        default=1
    )
    local_padrao = models.ForeignKey(
        LocalEstoque, on_delete=models.PROTECT,
        null=True, blank=True,
        verbose_name='Local de Estoque Padrão'
    )
    
    # XML Importação Padrões
    marca_padrao_xml = models.ForeignKey(Marca, on_delete=models.PROTECT, null=True, blank=True, verbose_name='Marca padrão')
    divisao_padrao_xml = models.ForeignKey(Divisao, on_delete=models.PROTECT, null=True, blank=True, verbose_name='Divisão padrão')
    unidade_venda_padrao_xml = models.ForeignKey(Unidade, on_delete=models.PROTECT, null=True, blank=True, verbose_name='Unidade padrão')
    local_padrao_xml = models.ForeignKey(LocalEstoque, on_delete=models.PROTECT, null=True, blank=True, related_name='empresas_local_xml', verbose_name='Local de estoque padrão')
    divisao_impostos_saida_padrao = models.ForeignKey(
        DivisaoImpostosSaida, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='empresas_padrao',
        verbose_name='Regra de impostos padrão'
    )

    # Precificação & Despesas Operacionais (Rateio de Despesas Fixas)
    faturamento_medio_mensal = models.DecimalField(
        max_digits=14, decimal_places=2, default=0,
        verbose_name='Faturamento Médio Mensal (R$)',
        help_text='Base usada para calcular automaticamente o % de Despesa Operacional a partir das Despesas Fixas.'
    )
    percentual_despesa_operacional_padrao = models.DecimalField(
        max_digits=6, decimal_places=2, default=0,
        verbose_name='Despesa Operacional Padrão (%)',
        help_text='Usado como fallback quando não houver faturamento médio cadastrado ou como override manual.'
    )
    percentual_imposto_venda_padrao = models.DecimalField(
        max_digits=6, decimal_places=2, default=0,
        verbose_name='Imposto Médio na Venda (%)',
        help_text='Ex.: Alíquota efetiva do Simples Nacional sobre vendas (ex.: 6,00%).'
    )
    percentual_taxa_cartao_padrao = models.DecimalField(
        max_digits=6, decimal_places=2, default=0,
        verbose_name='Taxa Cartão / Comissão Padrão (%)',
        help_text='Percentual médio de taxa de maquininha/comissão sobre vendas.'
    )

    class Meta:
        db_table = 'empresas'
        verbose_name = 'Empresa'
        verbose_name_plural = 'Empresa'

    def __str__(self):
        return self.nome_fantasia or self.pessoa.nome

    @property
    def razao_social(self):
        return self.pessoa.nome if self.pessoa else ''

    @property
    def cnpj(self):
        return self.pessoa.cpf_cnpj if self.pessoa else ''

    @property
    def telefone(self):
        return self.telefone_principal or (self.pessoa.celular_principal if self.pessoa else '')

    @property
    def endereco(self):
        try:
            end = self.pessoa.endereco_principal_rel
            if end:
                partes = []
                if end.logradouro: partes.append(end.logradouro)
                if end.numero: partes.append(f'nº {end.numero}')
                if end.bairro: partes.append(end.bairro)
                return ', '.join(partes)
        except Exception:
            pass
        return ''

    @property
    def cidade(self):
        try:
            end = self.pessoa.endereco_principal_rel
            if end and end.cidade:
                return f'{end.cidade.nome}/{end.cidade.uf}'
        except Exception:
            pass
        return ''

    def obter_parametros_custo_operacional(self) -> dict:
        """
        Calcula o % de Despesa Operacional da empresa a partir das Despesas Fixas ativas
        divididas pelo faturamento médio mensal (ou faturamento real dos últimos 30 dias),
        com fallback para o percentual padrão cadastrado.
        """
        from datetime import timedelta
        from decimal import Decimal
        from django.db.models import Sum
        from django.utils import timezone
        from .financeiro_novo import DespesaFixa
        from .venda import MovimentacaoEstoque

        total_fixas = DespesaFixa.objects.filter(ativo=True).aggregate(
            total=Sum('valor_mensal')
        )['total'] or Decimal('0.00')

        limite_30d = timezone.localdate() - timedelta(days=30)
        fat_30d = MovimentacaoEstoque.objects.filter(
            tipo_movimento='VE',
            data__gte=limite_30d,
        ).aggregate(total=Sum('vr_total_liquido'))['total'] or Decimal('0.00')

        fat_informado = Decimal(str(self.faturamento_medio_mensal or 0))
        fat_base = fat_informado if fat_informado > 0 else fat_30d
        perc_manual = Decimal(str(self.percentual_despesa_operacional_padrao or 0)).quantize(Decimal('0.01'))

        if perc_manual > 0 and fat_informado <= 0:
            perc_op = perc_manual
            origem_op = 'MANUAL_PADRAO'
        elif total_fixas > 0 and fat_base > 0:
            perc_op = (total_fixas / fat_base * Decimal('100')).quantize(Decimal('0.01'))
            origem_op = 'CALCULADO_DESPESAS_FIXAS'
        else:
            perc_op = perc_manual
            origem_op = 'MANUAL_PADRAO'

        return {
            'total_despesas_fixas': total_fixas,
            'faturamento_medio_informado': fat_informado,
            'faturamento_ultimos_30d': fat_30d,
            'faturamento_base': fat_base,
            'percentual_despesa_operacional': perc_op,
            'origem_despesa_operacional': origem_op,
            'percentual_imposto_venda': Decimal(str(self.percentual_imposto_venda_padrao or 0)).quantize(Decimal('0.01')),
            'percentual_taxa_cartao': Decimal(str(self.percentual_taxa_cartao_padrao or 0)).quantize(Decimal('0.01')),
        }
