"""
Serviços do módulo de veículos.

Integrações externas são plugáveis e configuradas via variáveis de ambiente
(padrão decouple do projeto). Nenhuma depende de chave/contrato para o
funcionamento básico do cadastro.
"""
import requests
from decouple import config


class FipeClient:
    """
    Cliente de consulta à Tabela FIPE.

    Por padrão usa a API gratuita fipe.api.br (sem chave). A URL base pode
    ser sobrescrita por FIPE_API_URL nas variáveis de ambiente para trocar
    de provedor sem alterar o código.
    """
    BASE_URL = config('FIPE_API_URL', default='https://parallelum.com.br/fipe/api/v1')

    def _get(self, path, params=None):
        resp = requests.get(f'{self.BASE_URL}/{path}', params=params, timeout=15)
        resp.raise_for_status()
        return resp.json()

    def listar_marcas(self, tipo='carros'):
        return self._get(f'{tipo}/marcas')

    def listar_modelos(self, codigo_marca, tipo='carros'):
        return self._get(f'{tipo}/marcas/{codigo_marca}/modelos')

    def listar_anos(self, codigo_marca, codigo_modelo, tipo='carros'):
        return self._get(f'{tipo}/marcas/{codigo_marca}/modelos/{codigo_modelo}/anos')

    def consultar_preco(self, codigo_marca, codigo_modelo, codigo_ano, tipo='carros'):
        return self._get(f'{tipo}/marcas/{codigo_marca}/modelos/{codigo_modelo}/anos/{codigo_ano}')


class ConsultaPlacaClient:
    """
    Consulta de dados do veículo pela placa usando a APIBrasil.

    A APIBrasil oferece duas rotas:
      1. /consulta/veiculos/credits  -> só BearerToken (debita saldo/consulta)
      2. /vehicles/dados             -> Bearer + DeviceToken (plano pago)

    Como o DeviceToken exige contratar um plano, usamos a rota de crédito,
    que só precisa do BearerToken. Em homologação (APIBRASIL_HOMOLOG=1) os
    dados são fictícios e NÃO debitam saldo — ideal para testar.

    Configuração (variáveis de ambiente):
      APIBRASIL_BEARER_TOKEN  -> BearerToken (app.apibrasil.io > Minhas APIs)
      APIBRASIL_HOMOLOG       -> '1' para dados fictícios (default), '0' produção
      APIBRASIL_DEVICE_TOKEN  -> opcional; se preenchido, usa a rota device
    """
    BASE_URL = config('APIBRASIL_URL', default='https://gateway.apibrasil.io/api/v2')

    def is_configured(self):
        return bool(config('APIBRASIL_BEARER_TOKEN', default=''))

    def _headers(self):
        headers = {
            'Authorization': f'Bearer {config("APIBRASIL_BEARER_TOKEN")}',
            'Content-Type': 'application/json',
        }
        return headers

    def consultar_por_placa(self, placa):
        """
        Retorna um dict com dados do veículo ou None se não configurado.
        """
        if not self.is_configured():
            return None
        placa = normalizar_placa(placa)
        if not placa:
            raise RuntimeError('Placa inválida.')

        headers = self._headers()
        homolog = config('APIBRASIL_HOMOLOG', default='1') != '0'

        # Prefere a rota device se houver DeviceToken; senão usa crédito.
        device_token = config('APIBRASIL_DEVICE_TOKEN', default='')
        if device_token:
            path = '/vehicles/dados'
            headers['DeviceToken'] = device_token
        else:
            path = '/consulta/veiculos/credits'

        corpo = {'placa': placa}
        if homolog:
            corpo['homolog'] = True

        resp = requests.post(
            f'{self.BASE_URL}{path}',
            headers=headers,
            json=corpo,
            timeout=30,
        )
        try:
            data = resp.json()
        except ValueError:
            data = {'message': resp.text}
        if resp.status_code >= 400:
            msg = data.get('message') or data
            if 'Plano ativo' in str(msg) or 'não está disponível' in str(msg) or 'nao esta disponivel' in str(msg).lower():
                raise RuntimeError(
                    'Sua conta APIBrasil não possui o serviço de consulta de veículos ativo. '
                    'Ative um plano/device de veículos em app.apibrasil.io (Minhas APIs > Placa Dados) '
                    'para usar a consulta por placa.'
                )
            raise RuntimeError(f'APIBrasil {resp.status_code}: {msg}')

        veiculo = data.get('dados') or data.get('return') or data
        return {
            'renavam': str(veiculo.get('renavam', '')),
            'chassi': str(veiculo.get('chassi', '')),
            'placa': str(veiculo.get('placa', placa)),
            'marca': str(veiculo.get('marca', '')),
            'modelo': str(veiculo.get('modelo', '')),
            'cor': str(veiculo.get('cor', '')),
            'ano_fabricacao': veiculo.get('anoFabricacao') or veiculo.get('ano_fabricacao'),
            'ano_modelo': veiculo.get('anoModelo') or veiculo.get('ano_modelo'),
            'combustivel': str(veiculo.get('combustivel', '')),
            'motor': str(veiculo.get('motor', '')),
        }


def normalizar_placa(placa):
    """Remove máscaras e normaliza a placa para o padrão alfanumérico."""
    if not placa:
        return ''
    placa = placa.upper().replace('-', '').replace(' ', '').strip()
    return placa


def _obter_empresa():
    from apps.cadastros.models import Empresa
    empresa = Empresa.objects.first()
    if not empresa:
        raise ValueError('Nenhuma empresa cadastrada.')
    return empresa


def _garantir_produto_veiculo(veiculo):
    """Garante que o veículo tenha um Produto vinculado para movimentação e NF-e."""
    if veiculo.produto_id:
        return veiculo.produto
    from apps.cadastros.models import Produto, Marca, Divisao, Unidade, NCM
    marca, _ = Marca.objects.get_or_create(nome=veiculo.marca.nome)
    divisao = Divisao.objects.first()
    if not divisao:
        divisao = Divisao.objects.create(nome='Veículos')
    unidade = Unidade.objects.filter(simbolo='UN').first() or Unidade.objects.first()
    if not unidade:
        unidade = Unidade.objects.create(simbolo='UN')
    ncm_cod = (veiculo.ncm or '87032310').strip()[:8]
    ncm = NCM.objects.filter(ncm=ncm_cod).first() or NCM.objects.first()
    if not ncm:
        ncm = NCM.objects.create(ncm=ncm_cod, descricao='Automóvel de passageiros')
    produto = Produto.objects.create(
        nome=f'{veiculo.marca.nome} {veiculo.modelo.nome} {veiculo.placa or veiculo.chassi}'.strip()[:255],
        marca=marca,
        divisao=divisao,
        unidade_venda=unidade,
        ncm=ncm,
        preco_venda=veiculo.preco_venda or 0,
        custo_referencia=veiculo.valor_custo or 0,
        cfop_venda_estadual=veiculo.cfop or '5102',
    )
    veiculo.produto = produto
    veiculo.save(update_fields=['produto'])
    return produto


def _proximo_numero_venda_veiculo() -> str:
    from .models import VendaVeiculo
    ultima = VendaVeiculo.objects.order_by('-id').first()
    seq = (ultima.id if ultima else 0) + 1
    while VendaVeiculo.objects.filter(numero=f'VV-{seq:05d}').exists():
        seq += 1
    return f'VV-{seq:05d}'


def _criar_nfe_veiculo(
    *,
    veiculo,
    pessoa,
    tipo_operacao: int,
    natureza_operacao: str,
    valor: 'Decimal',
    cfop_base: str,
    pagamentos_nfe: list[dict],
    mov=None,
    usuario=None,
    modalidade_frete: int = 9,
    informacoes_adicionais: str = '',
):
    """Cria uma NF-e (modelo 55) limpa de entrada (compra) ou saída (venda) de veículo."""
    from decimal import Decimal
    from django.utils import timezone
    from apps.fiscal.engine.calculator import recalcular_totais_nfe
    from apps.fiscal.engine.resolver import determinar_id_dest, obter_uf_pessoa
    from apps.fiscal.models import NFe, NFeItem, NFePagamento
    from apps.fiscal.services import NFeService

    empresa = _obter_empresa()
    produto = _garantir_produto_veiculo(veiculo)
    serie = empresa.serie_nfe or 1
    ultima_nfe = NFe.objects.filter(empresa=empresa, modelo='55', serie=serie).order_by('-numero').first()
    novo_numero = (ultima_nfe.numero or 0) + 1 if ultima_nfe else 1

    agora = timezone.now()
    cnf_val = NFeService.gerar_cnf()
    chave = NFeService.gerar_chave_acesso(
        empresa, agora.year, agora.month,
        empresa.pessoa.cpf_cnpj, '55', serie, novo_numero, 1, cnf_val
    )

    uf_emit = (empresa.uf_web_service_nfe or 'PR').upper()
    uf_dest = obter_uf_pessoa(pessoa) or uf_emit
    id_dest = determinar_id_dest(uf_emit, uf_dest, modelo='55')

    cfop = (cfop_base or ('1102' if tipo_operacao == 0 else '5102')).strip()
    if id_dest == 2 and cfop.startswith('1'):
        cfop = '2' + cfop[1:]
    elif id_dest == 2 and cfop.startswith('5'):
        cfop = '6' + cfop[1:]

    doc_digits = ''.join(ch for ch in str(getattr(pessoa, 'cpf_cnpj', '') or '') if ch.isdigit())
    ie_raw = getattr(pessoa, 'rg_ie', '') or ''
    ie_digits = ''.join(ch for ch in str(ie_raw) if ch.isdigit())
    tem_ie = bool(ie_digits and len(doc_digits) == 14 and 'ISENT' not in str(ie_raw).upper())
    consumo_final = not tem_ie

    simples = getattr(empresa, 'crt_nfe', 1) == 1
    csosn_val = (veiculo.csosn or '102') if simples else ''
    cst_val = '' if simples else (veiculo.cst_icms or '00')
    if simples and consumo_final and csosn_val in ('101', '201', '202', '203'):
        csosn_val = '102'

    aliq_icms = Decimal(str(veiculo.aliquota_icms or 0))
    bc_icms = valor if (not simples and aliq_icms > 0) else Decimal('0.00')
    vl_icms = (bc_icms * aliq_icms / Decimal('100')).quantize(Decimal('0.01'))

    desc_veic = (
        f'{veiculo.marca.nome} {veiculo.modelo.nome} '
        f'{veiculo.ano_fabricacao}/{veiculo.ano_modelo} '
        f'PLACA {veiculo.placa or "S/PLACA"} CHASSI {veiculo.chassi} '
        f'RENAVAM {veiculo.renavam or "N/I"}'
    ).strip()

    obs_completa = (
        f'VEICULO: {desc_veic} | COR: {veiculo.cor or "N/I"} | KM: {veiculo.kilometragem}'
        + (f' | {informacoes_adicionais}' if informacoes_adicionais else '')
    )[:2000]

    nfe = NFe.objects.create(
        movimentacao=mov,
        empresa=empresa,
        destinatario=pessoa,
        modelo='55',
        serie=serie,
        numero=novo_numero,
        chave_acesso=chave,
        tipo_operacao=tipo_operacao,
        natureza_operacao=natureza_operacao[:60],
        id_dest=id_dest,
        finalidade=1,
        consumo_final=consumo_final,
        presenca_comprador=1,
        modalidade_frete=modalidade_frete,
        informacoes_adicionais=obs_completa,
        status='DIGITACAO',
        data_emissao=agora,
    )

    item = NFeItem.objects.create(
        nfe=nfe,
        produto=produto,
        veiculo=veiculo,
        numero_item=1,
        codigo_produto=str(produto.pk_chave),
        ean='SEM GTIN',
        nome=desc_veic[:120],
        ncm=(veiculo.ncm or '87032310').zfill(8)[:8],
        cest='0000000',
        cfop=cfop[:4],
        unidade='UN',
        quantidade=Decimal('1.0000'),
        valor_unitario=valor,
        valor_total=valor,
        origem=str(veiculo.origem or '0')[:1],
        cst_icms=cst_val,
        csosn=csosn_val,
        aliquota_icms=aliq_icms,
        base_calculo_icms=bc_icms,
        valor_icms=vl_icms,
        cst_pis=(veiculo.cst_pis or '49')[:2],
        aliquota_pis=Decimal(str(veiculo.aliquota_pis or 0)),
        cst_cofins=(veiculo.cst_cofins or '49')[:2],
        aliquota_cofins=Decimal(str(veiculo.aliquota_cofins or 0)),
    )

    recalcular_totais_nfe(nfe, itens=[item], salvar=True)

    for pg in pagamentos_nfe:
        NFePagamento.objects.create(
            nfe=nfe,
            tipo_pagamento=pg.get('tipo_pagamento'),
            forma_pagamento=int(pg.get('forma_pagamento') or 99),
            valor=Decimal(str(pg.get('valor') or 0)),
            integracao_pagamento='O',
        )

    xml_bytes = NFeService.gerar_xml_nfe(nfe)
    nfe.xml_enviado = xml_bytes.decode('utf-8')
    nfe.status = 'VALIDADO'
    nfe.save(update_fields=['xml_enviado', 'status'])
    return nfe


def _cadastrar_ou_obter_veiculo_troca(veiculo_troca_id, troca_novo, cliente, valor_troca):
    """Retorna o Veiculo recebido na troca (existente ou cadastrado na hora)."""
    from decimal import Decimal
    from .models import MarcaVeiculo, ModeloVeiculo, Veiculo

    if veiculo_troca_id:
        v = Veiculo.objects.get(pk=int(veiculo_troca_id))
        v.dono_recibo = cliente
        v.valor_custo = valor_troca
        if not v.preco_venda or v.preco_venda <= 0:
            v.preco_venda = (valor_troca * Decimal('1.15')).quantize(Decimal('0.01'))
        v.status = 'EM_ESTOQUE'
        v.save(update_fields=['dono_recibo', 'valor_custo', 'preco_venda', 'status'])
        return v

    if troca_novo and isinstance(troca_novo, dict):
        chassi = str(troca_novo.get('chassi') or '').strip().upper()
        placa = normalizar_placa(troca_novo.get('placa') or '')
        if len(chassi) != 17:
            raise ValueError('O chassi do veículo de troca deve ter exatamente 17 caracteres alfanuméricos.')

        marca = None
        if troca_novo.get('marca_id'):
            marca = MarcaVeiculo.objects.filter(pk=int(troca_novo['marca_id'])).first()
        if not marca:
            marca_nome = str(troca_novo.get('marca_nome') or 'OUTROS').strip()
            marca, _ = MarcaVeiculo.objects.get_or_create(nome=marca_nome)

        ano_fab = int(troca_novo.get('ano_fabricacao') or 2020)
        ano_mod = int(troca_novo.get('ano_modelo') or ano_fab)
        modelo = None
        if troca_novo.get('modelo_id'):
            modelo = ModeloVeiculo.objects.filter(pk=int(troca_novo['modelo_id'])).first()
        if not modelo:
            modelo_nome = str(troca_novo.get('modelo_nome') or 'MODELO').strip()
            modelo, _ = ModeloVeiculo.objects.get_or_create(
                marca=marca, nome=modelo_nome, ano_modelo=ano_mod
            )

        preco_revenda = Decimal(str(troca_novo.get('preco_venda') or 0))
        if preco_revenda <= 0:
            preco_revenda = (valor_troca * Decimal('1.15')).quantize(Decimal('0.01'))

        return Veiculo.objects.create(
            chassi=chassi,
            placa=placa[:8],
            renavam=str(troca_novo.get('renavam') or '')[:11],
            marca=marca,
            modelo=modelo,
            cor=str(troca_novo.get('cor') or '')[:50],
            ano_fabricacao=ano_fab,
            ano_modelo=ano_mod,
            combustivel=str(troca_novo.get('combustivel') or 'F')[:10],
            kilometragem=int(troca_novo.get('kilometragem') or 0),
            dono_recibo=cliente,
            valor_custo=valor_troca,
            preco_venda=preco_revenda,
            status='EM_ESTOQUE',
            observacoes='Recebido como entrada (troca) em venda de veículo.',
        )
    return None


def vender_veiculo(
    veiculo_id,
    cliente_id,
    pagamentos=None,
    veiculo_troca_id=None,
    troca_novo=None,
    valor_troca=0,
    valor_venda=None,
    desconto=0,
    data_venda=None,
    vendedor_id=None,
    local=None,
    observacoes='',
    gerar_nfe=True,
    transmitir_nfe=False,
    usuario=None,
    modalidade_frete=9,
):
    """
    Registra uma VendaVeiculo completa:
    - Múltiplas formas de pagamento (com parcelas/vencimentos no Contas a Receber)
    - Veículo recebido na troca (existente ou cadastrado na hora), entrando em EM_ESTOQUE
    - MovimentacaoEstoque + NF-e de Venda (Saída) limpa sem duplicação de pagamentos
    """
    from datetime import date, timedelta
    from decimal import Decimal
    from django.db import transaction
    from apps.cadastros.models import (
        ItemMovimentacaoEstoque,
        MovimentacaoEstoque,
        Pessoa,
        TipoPagamento,
        TituloFinanceiro,
    )
    from apps.fiscal.services import NFeService
    from .models import PagamentoVendaVeiculo, Veiculo, VendaVeiculo

    with transaction.atomic():
        veiculo = Veiculo.objects.select_for_update().select_related('marca', 'modelo').get(pk=veiculo_id)
        if veiculo.status not in ('EM_ESTOQUE', 'RESERVADO'):
            raise ValueError('Veículo não está disponível em estoque para venda.')

        cliente = Pessoa.objects.get(pk=cliente_id)
        produto = _garantir_produto_veiculo(veiculo)

        valor_tabela = Decimal(str(veiculo.preco_venda or 0))
        desc_dec = max(Decimal('0.00'), Decimal(str(desconto or 0)))
        if valor_venda is not None and str(valor_venda) != '':
            valor_final = Decimal(str(valor_venda))
        else:
            valor_final = max(Decimal('0.00'), valor_tabela - desc_dec)
        if valor_final <= 0:
            raise ValueError('Informe um valor de venda válido maior que zero.')

        valor_troca_dec = max(Decimal('0.00'), Decimal(str(valor_troca or 0)))
        pagamentos_limpos = []
        total_pag = Decimal('0.00')
        for p in (pagamentos or []):
            val_p = Decimal(str(p.get('valor') or 0))
            if val_p <= 0:
                continue
            tp = TipoPagamento.objects.filter(pk_tipo_pagamento=p.get('tipo_pagamento_id')).first()
            if not tp:
                raise ValueError('Forma de pagamento inválida.')
            parcelas = max(1, int(p.get('parcelas') or 1))
            venc_raw = p.get('primeiro_vencimento') or None
            if isinstance(venc_raw, str) and venc_raw.strip():
                venc = date.fromisoformat(venc_raw.strip()[:10])
            elif isinstance(venc_raw, date):
                venc = venc_raw
            else:
                venc = data_venda or date.today()
            pagamentos_limpos.append({
                'tipo_pagamento': tp,
                'valor': val_p,
                'parcelas': parcelas,
                'primeiro_vencimento': venc,
                'observacao': str(p.get('observacao') or '')[:200],
            })
            total_pag += val_p

        if (total_pag + valor_troca_dec) < (valor_final - Decimal('0.01')):
            raise ValueError(
                f'Soma dos pagamentos + troca (R$ {total_pag + valor_troca_dec:.2f}) '
                f'é menor que o valor da venda (R$ {valor_final:.2f}).'
            )

        veiculo_troca_obj = None
        if valor_troca_dec > 0 and (veiculo_troca_id or troca_novo):
            veiculo_troca_obj = _cadastrar_ou_obter_veiculo_troca(
                veiculo_troca_id, troca_novo, cliente, valor_troca_dec
            )

        dt_venda = data_venda or date.today()
        if isinstance(dt_venda, str):
            dt_venda = date.fromisoformat(dt_venda[:10])

        mov = MovimentacaoEstoque.objects.create(
            pessoa=cliente,
            tipo_movimento='VE',
            emitir_nfe=bool(gerar_nfe),
            tipo_documento_fiscal='55',
            cfop=veiculo.cfop or '5102',
            vr_total_bruto=valor_final,
            vr_total_liquido=valor_final,
            vr_desconto=desc_dec,
            local=local,
            vendedor_id=vendedor_id or None,
            usuario_criacao=usuario,
            observacao=f'Venda de veículo {veiculo}',
        )
        ItemMovimentacaoEstoque.objects.create(
            movimentacao=mov,
            produto=produto,
            local=local,
            quantidade=-1,
            vr_unitario_bruto=valor_final,
            vr_total_bruto=valor_final,
            vr_total_liquido=valor_final,
        )
        mov.recalcular_totais()

        venda = VendaVeiculo.objects.create(
            numero=_proximo_numero_venda_veiculo(),
            veiculo=veiculo,
            cliente=cliente,
            vendedor_id=vendedor_id or None,
            data_venda=dt_venda,
            valor_tabela=valor_tabela,
            desconto=desc_dec,
            valor_venda=valor_final,
            veiculo_troca=veiculo_troca_obj,
            valor_troca=valor_troca_dec,
            status='CONCLUIDA',
            movimentacao=mov,
            observacoes=(observacoes or '').strip(),
            usuario_criacao=usuario,
        )

        # Salva pagamentos da venda e gera Contas a Receber detalhado por parcela
        pagamentos_nfe = []
        for idx_pg, pg in enumerate(pagamentos_limpos, 1):
            PagamentoVendaVeiculo.objects.create(
                venda=venda,
                tipo_pagamento=pg['tipo_pagamento'],
                valor=pg['valor'],
                parcelas=pg['parcelas'],
                primeiro_vencimento=pg['primeiro_vencimento'],
                observacao=pg['observacao'],
            )
            forma_sefaz = int(getattr(pg['tipo_pagamento'], 'forma_pagamento_nfe', None) or 99)
            pagamentos_nfe.append({
                'tipo_pagamento': pg['tipo_pagamento'],
                'forma_pagamento': forma_sefaz,
                'valor': pg['valor'],
            })

            qtd_parc = pg['parcelas']
            base_parc = (pg['valor'] / qtd_parc).quantize(Decimal('0.01'))
            for p_i in range(qtd_parc):
                val_parc = base_parc if p_i < qtd_parc - 1 else (pg['valor'] - base_parc * (qtd_parc - 1))
                venc_parc = pg['primeiro_vencimento'] + timedelta(days=30 * p_i)
                TituloFinanceiro.objects.create(
                    tipo='R',
                    pessoa=cliente,
                    tipo_pagamento=pg['tipo_pagamento'],
                    data_vencimento=venc_parc,
                    numero_documento=f'{venda.numero}-{idx_pg}/{p_i + 1}',
                    valor_documento=val_parc,
                    valor_saldo=val_parc,
                    situacao='ABERTO',
                    movimentacao_estoque=mov,
                    historico=f'Venda {venda.numero} - {veiculo} ({pg["tipo_pagamento"].tipo_pagamento})',
                    usuario_criacao=usuario,
                )

        if valor_troca_dec > 0:
            tp_outros = TipoPagamento.objects.filter(forma_pagamento_nfe=99).first() or TipoPagamento.objects.first()
            pagamentos_nfe.append({
                'tipo_pagamento': tp_outros,
                'forma_pagamento': 99,
                'valor': valor_troca_dec,
            })

        nfe = None
        if gerar_nfe:
            obs_nfe = f'Venda {venda.numero}'
            if veiculo_troca_obj:
                obs_nfe += f' | Troca: {veiculo_troca_obj} (R$ {valor_troca_dec:.2f})'
            nfe = _criar_nfe_veiculo(
                veiculo=veiculo,
                pessoa=cliente,
                tipo_operacao=1,
                natureza_operacao='VENDA DE VEICULO',
                valor=valor_final,
                cfop_base=veiculo.cfop or '5102',
                pagamentos_nfe=pagamentos_nfe,
                mov=mov,
                usuario=usuario,
                modalidade_frete=modalidade_frete,
                informacoes_adicionais=obs_nfe,
            )
            venda.nfe_venda = nfe
            venda.save(update_fields=['nfe_venda'])
            mov.chave_nfe = nfe.chave_acesso
            mov.nro_documento = str(nfe.numero)
            mov.serie = str(nfe.serie)
            mov.save(update_fields=['chave_nfe', 'nro_documento', 'serie'])

        veiculo.status = 'VENDIDO'
        veiculo.save(update_fields=['status'])

    if nfe and transmitir_nfe:
        nfe = NFeService.autorizar_nfe(nfe.pk)

    return {
        'venda': venda,
        'movimentacao': mov.pk_chave,
        'nfe': nfe.pk if nfe else None,
        'veiculo': veiculo.pk,
    }


def emitir_nota_compra(veiculo_id, fornecedor_id=None, valor_compra=None, usuario=None,
                       modalidade_frete=9, transmitir=False):
    """
    Emite a NF-e de ENTRADA (compra) do veículo usando o Dono do Recibo como remetente/fornecedor.
    """
    from datetime import date
    from decimal import Decimal
    from django.db import transaction
    from apps.cadastros.models import (
        ItemMovimentacaoEstoque,
        MovimentacaoEstoque,
        Pessoa,
        TipoPagamento,
        TituloFinanceiro,
    )
    from apps.fiscal.services import NFeService
    from .models import Veiculo

    with transaction.atomic():
        veiculo = Veiculo.objects.select_for_update(of=('self',)).select_related('marca', 'modelo', 'nfe_compra').get(pk=veiculo_id)

        if veiculo.nfe_compra_id and veiculo.nfe_compra.status in ('AUTORIZADO', 'ENVIADO', 'VALIDADO'):
            nfe = veiculo.nfe_compra
        else:
            fornecedor = Pessoa.objects.filter(pk=fornecedor_id).first() if fornecedor_id else veiculo.dono_recibo
            if not fornecedor:
                raise ValueError(
                    'Informe o Dono do Veículo (Recibo) para emitir a nota fiscal de compra.'
                )
            if veiculo.dono_recibo_id != fornecedor.pk:
                veiculo.dono_recibo = fornecedor
                veiculo.save(update_fields=['dono_recibo'])

            produto = _garantir_produto_veiculo(veiculo)
            valor = Decimal(str(valor_compra)) if valor_compra else (veiculo.valor_custo or veiculo.preco_venda)
            if not valor or valor <= 0:
                raise ValueError('Informe o Valor de Compra (Custo) do veículo antes de emitir a nota de entrada.')

            mov = MovimentacaoEstoque.objects.create(
                pessoa=fornecedor,
                tipo_movimento='CO',
                emitir_nfe=True,
                tipo_documento_fiscal='55',
                cfop=veiculo.cfop_entrada or '1102',
                vr_total_bruto=valor,
                vr_total_liquido=valor,
                usuario_criacao=usuario,
                observacao=f'Compra de veículo {veiculo}',
            )
            ItemMovimentacaoEstoque.objects.create(
                movimentacao=mov,
                produto=produto,
                local=veiculo.local,
                quantidade=1,
                vr_unitario_bruto=valor,
                vr_total_bruto=valor,
                vr_total_liquido=valor,
            )
            mov.recalcular_totais()

            tp_padrao = TipoPagamento.objects.filter(forma_pagamento_nfe=99).first() or TipoPagamento.objects.first()
            nfe = _criar_nfe_veiculo(
                veiculo=veiculo,
                pessoa=fornecedor,
                tipo_operacao=0,
                natureza_operacao='COMPRA DE VEICULO PARA REVENDA',
                valor=valor,
                cfop_base=veiculo.cfop_entrada or '1102',
                pagamentos_nfe=[{
                    'tipo_pagamento': tp_padrao,
                    'forma_pagamento': 90,
                    'valor': Decimal('0.00'),
                }],
                mov=mov,
                usuario=usuario,
                modalidade_frete=modalidade_frete,
                informacoes_adicionais='NF-e de Entrada - Aquisição de veículo usado conforme recibo/CRV.',
            )
            veiculo.nfe_compra = nfe
            veiculo.save(update_fields=['nfe_compra'])

            mov.chave_nfe = nfe.chave_acesso
            mov.nro_documento = str(nfe.numero)
            mov.serie = str(nfe.serie)
            mov.save(update_fields=['chave_nfe', 'nro_documento', 'serie'])

            TituloFinanceiro.objects.create(
                tipo='P',
                pessoa=fornecedor,
                data_vencimento=date.today(),
                numero_documento=str(nfe.numero),
                valor_documento=valor,
                valor_saldo=valor,
                situacao='ABERTO',
                movimentacao_estoque=mov,
                historico=f'Compra de veículo {veiculo}',
                usuario_criacao=usuario,
            )

    if transmitir:
        nfe = NFeService.autorizar_nfe(nfe.pk)

    return {'nfe': nfe.pk, 'veiculo': veiculo.pk}


def cancelar_venda_veiculo(venda_id):
    """Cancela uma VendaVeiculo, estornando o veículo para EM_ESTOQUE e cancelando títulos em aberto."""
    from django.db import transaction
    from apps.cadastros.models import TituloFinanceiro
    from .models import VendaVeiculo

    with transaction.atomic():
        venda = VendaVeiculo.objects.select_for_update(of=('self',)).select_related('veiculo', 'nfe_venda').get(pk=venda_id)
        if venda.status == 'CANCELADA':
            return venda
        if venda.nfe_venda_id and venda.nfe_venda.status == 'AUTORIZADO':
            raise ValueError('Cancele primeiro a NF-e de venda autorizada na SEFAZ antes de cancelar a venda.')
        venda.status = 'CANCELADA'
        venda.save(update_fields=['status'])
        venda.veiculo.status = 'EM_ESTOQUE'
        venda.veiculo.save(update_fields=['status'])
        if venda.movimentacao_id:
            TituloFinanceiro.objects.filter(
                movimentacao_estoque_id=venda.movimentacao_id,
                situacao='ABERTO',
            ).update(situacao='CANCELADO')
        return venda
