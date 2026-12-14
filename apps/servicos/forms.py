from datetime import timedelta
from decimal import Decimal

from django import forms
from django.utils import timezone

from apps.cadastros.models import (
    LocalEstoque,
    Pessoa,
    Produto,
    ProdutoVariacao,
    TipoPagamento,
)
from apps.veiculos.models import Veiculo

from .models import (
    Equipamento,
    ItemOrcamento,
    ItemOrdemServico,
    Orcamento,
    OrdemServico,
    OrdemServicoAnexo,
)

INPUT_CLS = 'w-full border border-gray-300 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-blue-500'


def _widgets(select_fields=()):
    widgets = {}
    for field in select_fields:
        widgets[field] = forms.Select(attrs={'class': INPUT_CLS})
    return widgets


class OrcamentoForm(forms.ModelForm):
    class Meta:
        model = Orcamento
        fields = [
            'pessoa', 'cliente_nao_identificado', 'nome_cliente', 'cpf_cnpj_cliente',
            'vendedor', 'data_emissao', 'data_validade', 'situacao',
            'forma_pagamento', 'condicao_pagamento', 'parcelas',
            'primeiro_vencimento', 'intervalo_dias',
            'desconto_total', 'tipo_desconto_total', 'acrescimo_total',
            'frete', 'modalidade_frete', 'transportadora',
            'observacoes', 'observacoes_internas',
        ]
        widgets = {
            'pessoa': forms.Select(attrs={'class': INPUT_CLS}),
            'cliente_nao_identificado': forms.CheckboxInput(attrs={'class': 'rounded border-gray-300'}),
            'nome_cliente': forms.TextInput(attrs={'class': INPUT_CLS}),
            'cpf_cnpj_cliente': forms.TextInput(attrs={'class': INPUT_CLS}),
            'vendedor': forms.Select(attrs={'class': INPUT_CLS}),
            'data_emissao': forms.DateInput(attrs={'class': INPUT_CLS, 'type': 'date'}),
            'data_validade': forms.DateInput(attrs={'class': INPUT_CLS, 'type': 'date'}),
            'situacao': forms.Select(attrs={'class': INPUT_CLS}),
            'forma_pagamento': forms.Select(attrs={'class': INPUT_CLS}),
            'condicao_pagamento': forms.Select(attrs={'class': INPUT_CLS}),
            'parcelas': forms.NumberInput(attrs={'class': INPUT_CLS, 'min': 1}),
            'primeiro_vencimento': forms.DateInput(attrs={'class': INPUT_CLS, 'type': 'date'}),
            'intervalo_dias': forms.NumberInput(attrs={'class': INPUT_CLS, 'min': 0}),
            'desconto_total': forms.NumberInput(attrs={'class': INPUT_CLS, 'step': '0.01'}),
            'tipo_desconto_total': forms.Select(attrs={'class': INPUT_CLS}),
            'acrescimo_total': forms.NumberInput(attrs={'class': INPUT_CLS, 'step': '0.01'}),
            'frete': forms.NumberInput(attrs={'class': INPUT_CLS, 'step': '0.01'}),
            'modalidade_frete': forms.Select(attrs={'class': INPUT_CLS}),
            'transportadora': forms.Select(attrs={'class': INPUT_CLS}),
            'observacoes': forms.Textarea(attrs={'class': INPUT_CLS, 'rows': 3}),
            'observacoes_internas': forms.Textarea(attrs={'class': INPUT_CLS, 'rows': 3}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['pessoa'].queryset = Pessoa.objects.filter(cliente=True, inativo=False).order_by('nome')
        self.fields['vendedor'].queryset = Pessoa.objects.filter(vendedor=True, inativo=False).order_by('nome')
        self.fields['transportadora'].queryset = Pessoa.objects.filter(transportador=True, inativo=False).order_by('nome')
        self.fields['forma_pagamento'].queryset = TipoPagamento.objects.filter(ativo=True).order_by('tipo_pagamento')
        self.fields['situacao'].choices = [
            choice for choice in Orcamento.SITUACAO_CHOICES if choice[0] != 'CONVERTIDO'
        ]
        if not self.instance.pk:
            self.fields['data_emissao'].initial = timezone.localdate()

    def clean(self):
        cleaned = super().clean()
        if not cleaned.get('pessoa') and not cleaned.get('cliente_nao_identificado') and not cleaned.get('nome_cliente'):
            raise forms.ValidationError('Informe o cliente ou marque "Cliente não identificado" com o nome.')
        if not cleaned.get('data_validade') and cleaned.get('data_emissao'):
            cleaned['data_validade'] = cleaned['data_emissao'] + timedelta(days=30)
        return cleaned


class OrcamentoItemForm(forms.ModelForm):
    class Meta:
        model = ItemOrcamento
        fields = [
            'produto', 'variacao', 'descricao', 'unidade', 'quantidade',
            'vr_unitario', 'vr_desconto', 'vr_acrescimo', 'observacao', 'ordem',
        ]
        widgets = {
            'produto': forms.Select(attrs={'class': INPUT_CLS}),
            'variacao': forms.Select(attrs={'class': INPUT_CLS}),
            'descricao': forms.TextInput(attrs={'class': INPUT_CLS}),
            'unidade': forms.TextInput(attrs={'class': INPUT_CLS}),
            'quantidade': forms.NumberInput(attrs={'class': INPUT_CLS, 'step': '0.0001', 'min': '0.0001'}),
            'vr_unitario': forms.NumberInput(attrs={'class': INPUT_CLS, 'step': '0.0001', 'min': 0}),
            'vr_desconto': forms.NumberInput(attrs={'class': INPUT_CLS, 'step': '0.01', 'min': 0}),
            'vr_acrescimo': forms.NumberInput(attrs={'class': INPUT_CLS, 'step': '0.01', 'min': 0}),
            'observacao': forms.TextInput(attrs={'class': INPUT_CLS}),
            'ordem': forms.NumberInput(attrs={'class': INPUT_CLS, 'min': 0}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['produto'].queryset = Produto.objects.filter(
            permite_venda=True, inativo=False
        ).select_related('unidade_venda').order_by('nome')
        self.fields['variacao'].queryset = ProdutoVariacao.objects.filter(
            ativo=True
        ).select_related('produto').order_by('produto__nome', 'descricao')
        for field in ('variacao', 'descricao', 'unidade', 'vr_unitario',
                      'vr_desconto', 'vr_acrescimo', 'observacao', 'ordem'):
            self.fields[field].required = False

    def clean(self):
        cleaned = super().clean()
        produto = cleaned.get('produto')
        variacao = cleaned.get('variacao')
        quantidade = cleaned.get('quantidade') or Decimal('0')
        valor = cleaned.get('vr_unitario')

        if quantidade <= 0:
            raise forms.ValidationError('A quantidade deve ser maior que zero.')
        if produto is not None:
            if variacao is not None and variacao.produto_id != produto.pk:
                raise forms.ValidationError('A variação selecionada não pertence ao produto.')
            if not cleaned.get('descricao'):
                cleaned['descricao'] = produto.nome
            if not cleaned.get('unidade') and produto.unidade_venda_id:
                cleaned['unidade'] = produto.unidade_venda.nome
            if not valor:
                if variacao is not None and variacao.preco_venda is not None:
                    cleaned['vr_unitario'] = variacao.preco_venda
                else:
                    cleaned['vr_unitario'] = produto.preco_venda

        total = (
            quantidade * (cleaned.get('vr_unitario') or Decimal('0'))
            - (cleaned.get('vr_desconto') or Decimal('0'))
            + (cleaned.get('vr_acrescimo') or Decimal('0'))
        )
        if total < 0:
            raise forms.ValidationError('O desconto não pode deixar o total do item negativo.')
        return cleaned


class OrdemServicoForm(forms.ModelForm):
    class Meta:
        model = OrdemServico
        fields = [
            'tipo', 'pessoa', 'equipamento', 'veiculo',
            'acessorios', 'estado_visual',
            'valor_declarado', 'defeito_relatado', 'diagnostico', 'solucao',
            'garantia', 'garantia_ate', 'data_previsao', 'tecnico', 'vendedor',
            'forma_pagamento', 'condicao_pagamento', 'parcelas',
            'primeiro_vencimento', 'intervalo_dias', 'desconto_total',
            'acrescimo_total', 'frete', 'observacoes',
        ]
        widgets = {
            'tipo': forms.Select(attrs={'class': INPUT_CLS}),
            'pessoa': forms.HiddenInput(attrs={'x-ref': 'pessoaInput'}),
            'equipamento': forms.HiddenInput(attrs={'x-ref': 'equipamentoInput'}),
            'veiculo': forms.Select(attrs={'class': INPUT_CLS}),
            'acessorios': forms.Textarea(attrs={'class': INPUT_CLS, 'rows': 2}),
            'estado_visual': forms.Textarea(attrs={'class': INPUT_CLS, 'rows': 2}),
            'valor_declarado': forms.NumberInput(attrs={'class': INPUT_CLS, 'step': '0.01'}),
            'defeito_relatado': forms.Textarea(attrs={'class': INPUT_CLS, 'rows': 3}),
            'diagnostico': forms.Textarea(attrs={'class': INPUT_CLS, 'rows': 3}),
            'solucao': forms.Textarea(attrs={'class': INPUT_CLS, 'rows': 3}),
            'garantia': forms.Select(attrs={'class': INPUT_CLS}),
            'garantia_ate': forms.DateInput(attrs={'class': INPUT_CLS, 'type': 'date'}),
            'data_previsao': forms.DateInput(attrs={'class': INPUT_CLS, 'type': 'date'}),
            'tecnico': forms.Select(attrs={'class': INPUT_CLS}),
            'vendedor': forms.Select(attrs={'class': INPUT_CLS}),
            'forma_pagamento': forms.Select(attrs={'class': INPUT_CLS}),
            'condicao_pagamento': forms.Select(attrs={'class': INPUT_CLS}),
            'parcelas': forms.NumberInput(attrs={'class': INPUT_CLS, 'min': 1}),
            'primeiro_vencimento': forms.DateInput(attrs={'class': INPUT_CLS, 'type': 'date'}),
            'intervalo_dias': forms.NumberInput(attrs={'class': INPUT_CLS, 'min': 0}),
            'desconto_total': forms.NumberInput(attrs={'class': INPUT_CLS, 'step': '0.01'}),
            'acrescimo_total': forms.NumberInput(attrs={'class': INPUT_CLS, 'step': '0.01'}),
            'frete': forms.NumberInput(attrs={'class': INPUT_CLS, 'step': '0.01'}),
            'observacoes': forms.Textarea(attrs={'class': INPUT_CLS, 'rows': 3}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['pessoa'].queryset = Pessoa.objects.filter(cliente=True, inativo=False).order_by('nome')
        self.fields['equipamento'].queryset = Equipamento.objects.filter(
            ativo=True
        ).select_related('pessoa').order_by('descricao')
        self.fields['veiculo'].queryset = Veiculo.objects.select_related('marca', 'modelo').order_by('-atualizado_em')
        self.fields['tecnico'].queryset = Pessoa.objects.filter(funcionario=True, inativo=False).order_by('nome')
        self.fields['vendedor'].queryset = Pessoa.objects.filter(vendedor=True, inativo=False).order_by('nome')
        self.fields['forma_pagamento'].queryset = TipoPagamento.objects.filter(ativo=True).order_by('tipo_pagamento')
        for field in ('valor_declarado', 'garantia', 'parcelas', 'intervalo_dias',
                      'desconto_total', 'acrescimo_total', 'frete', 'condicao_pagamento'):
            self.fields[field].required = False
        if not self.instance.pk:
            self.fields['parcelas'].initial = 1
            self.fields['intervalo_dias'].initial = 30

    def clean(self):
        cleaned = super().clean()
        tipo = cleaned.get('tipo')
        pessoa = cleaned.get('pessoa')
        equipamento = cleaned.get('equipamento')
        veiculo = cleaned.get('veiculo')
        defeito = (cleaned.get('defeito_relatado') or '').strip()

        if cleaned.get('valor_declarado') in (None, ''):
            cleaned['valor_declarado'] = Decimal('0')
        if not cleaned.get('garantia'):
            cleaned['garantia'] = 'SEM_INFORMACAO'
        if not cleaned.get('condicao_pagamento'):
            cleaned['condicao_pagamento'] = 'AV'
        if not cleaned.get('parcelas'):
            cleaned['parcelas'] = 1
        if not cleaned.get('intervalo_dias'):
            cleaned['intervalo_dias'] = 30
        if cleaned.get('desconto_total') in (None, ''):
            cleaned['desconto_total'] = Decimal('0')
        if cleaned.get('acrescimo_total') in (None, ''):
            cleaned['acrescimo_total'] = Decimal('0')
        if cleaned.get('frete') in (None, ''):
            cleaned['frete'] = Decimal('0')

        if tipo == 'BALCAO' and pessoa is None:
            raise forms.ValidationError('Informe o cliente para uma OS de balcão.')
        if equipamento is None and veiculo is None:
            raise forms.ValidationError('Selecione ou cadastre o equipamento da OS.')
        if len(defeito) < 3:
            raise forms.ValidationError('Descreva o defeito relatado com pelo menos 3 caracteres.')
        return cleaned


class OrdemServicoItemForm(forms.ModelForm):
    class Meta:
        model = ItemOrdemServico
        fields = [
            'tipo', 'produto', 'variacao', 'descricao', 'quantidade',
            'vr_unitario', 'vr_desconto', 'coberto_garantia', 'local',
            'numero_serie_peca', 'ordem',
        ]
        widgets = {
            'tipo': forms.Select(attrs={'class': INPUT_CLS}),
            'produto': forms.Select(attrs={'class': INPUT_CLS}),
            'variacao': forms.Select(attrs={'class': INPUT_CLS}),
            'descricao': forms.TextInput(attrs={'class': INPUT_CLS}),
            'quantidade': forms.NumberInput(attrs={'class': INPUT_CLS, 'step': '0.0001', 'min': '0.0001'}),
            'vr_unitario': forms.NumberInput(attrs={'class': INPUT_CLS, 'step': '0.0001', 'min': 0}),
            'vr_desconto': forms.NumberInput(attrs={'class': INPUT_CLS, 'step': '0.01', 'min': 0}),
            'coberto_garantia': forms.CheckboxInput(attrs={'class': 'rounded border-gray-300'}),
            'local': forms.Select(attrs={'class': INPUT_CLS}),
            'numero_serie_peca': forms.TextInput(attrs={'class': INPUT_CLS}),
            'ordem': forms.NumberInput(attrs={'class': INPUT_CLS, 'min': 0}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        tipo = None
        if self.data:
            tipo = self.data.get(self.add_prefix('tipo'))
        produtos = Produto.objects.filter(permite_venda=True, inativo=False)
        if tipo == 'SERVICO':
            produtos = produtos.filter(tipo_produto='SERVICO')
        elif tipo == 'PECA':
            produtos = produtos.exclude(tipo_produto='SERVICO')
        self.fields['produto'].queryset = produtos.select_related('unidade_venda').order_by('nome')
        self.fields['variacao'].queryset = ProdutoVariacao.objects.filter(
            ativo=True
        ).select_related('produto').order_by('produto__nome', 'descricao')
        self.fields['local'].queryset = LocalEstoque.objects.filter(ativo=True).order_by('local')
        self.fields['produto'].required = False
        for field in ('variacao', 'descricao', 'vr_unitario', 'vr_desconto',
                      'coberto_garantia', 'local', 'numero_serie_peca', 'ordem'):
            self.fields[field].required = False

    def clean(self):
        cleaned = super().clean()
        produto = cleaned.get('produto')
        variacao = cleaned.get('variacao')
        quantidade = cleaned.get('quantidade') or Decimal('0')
        descricao = (cleaned.get('descricao') or '').strip()

        if quantidade <= 0:
            raise forms.ValidationError('A quantidade deve ser maior que zero.')
        if produto is not None:
            cleaned['descricao'] = descricao or produto.nome
            if variacao is not None and variacao.produto_id != produto.pk:
                raise forms.ValidationError('A variação selecionada não pertence ao produto.')
            if not cleaned.get('vr_unitario'):
                if variacao is not None and variacao.preco_venda is not None:
                    cleaned['vr_unitario'] = variacao.preco_venda
                else:
                    cleaned['vr_unitario'] = produto.preco_venda
            if produto.tipo_produto == 'SERVICO':
                cleaned['tipo'] = 'SERVICO'
            elif not cleaned.get('tipo'):
                cleaned['tipo'] = 'PECA'
        else:
            if len(descricao) < 3:
                raise forms.ValidationError(
                    'Selecione um produto/serviço cadastrado ou descreva o serviço livre.'
                )
            cleaned['descricao'] = descricao
            cleaned['tipo'] = 'SERVICO'
            cleaned['variacao'] = None
        return cleaned


class OrdemServicoAnexoForm(forms.ModelForm):
    class Meta:
        model = OrdemServicoAnexo
        fields = ['arquivo', 'nome', 'tipo']
        widgets = {
            'arquivo': forms.ClearableFileInput(attrs={'class': INPUT_CLS}),
            'nome': forms.TextInput(attrs={'class': INPUT_CLS}),
            'tipo': forms.TextInput(attrs={'class': INPUT_CLS}),
        }
