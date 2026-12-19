"""
Serviços Fiscais Avançados:
1. NF-e de Devolução (finNFe=4 + NFref) com seleção item a item e quantidade parcial:
   - Devolução de Compra (a partir de Entrada / NotaEntradaFiscal)
   - Devolução de Venda (a partir de NF-e autorizada de Saída)
2. Pacote Contador (Fechamento Mensal em .zip com XMLs organizados + Resumo CSV + envio por e-mail)
"""

import calendar
import csv
import io
import zipfile
from datetime import date
from decimal import Decimal

from django.conf import settings
from django.core.mail import EmailMessage
from django.db import transaction
from django.utils import timezone

from apps.cadastros.models import (
    Empresa,
    ItemMovimentacaoEstoque,
    LocalEstoque,
    MovimentacaoEstoque,
    SaldoEstoque,
)
from .engine.calculator import recalcular_totais_nfe
from .engine.resolver import determinar_id_dest, obter_uf_pessoa
from .models import NFe, NFeItem, NFePagamento, NFSe, NotaEntradaFiscal
from .services import NFeService


def _q2(v) -> Decimal:
    return Decimal(str(v or 0)).quantize(Decimal('0.01'))


def _cfop_devolucao_compra(cfop_orig: str, id_dest: int) -> str:
    """Converte CFOP de entrada (1xxx/2xxx) para CFOP de devolução ao fornecedor (5xxx/6xxx)."""
    prefixo = '6' if id_dest == 2 else '5'
    cod = (cfop_orig or '').strip()
    if cod in ('1403', '2403', '1401', '2401', '5405', '6403', '6401'):
        return f'{prefixo}411'  # Devolução de compra com ST
    if cod in ('1101', '2101'):
        return f'{prefixo}201'  # Devolução de compra para industrialização
    return f'{prefixo}202'      # Devolução de compra para comercialização


def _cfop_devolucao_venda(cfop_orig: str, id_dest: int) -> str:
    """Converte CFOP de saída (5xxx/6xxx) para CFOP de devolução de venda (1xxx/2xxx)."""
    prefixo = '2' if id_dest == 2 else '1'
    cod = (cfop_orig or '').strip()
    if cod in ('5405', '5403', '6403', '6404', '5401', '6401'):
        return f'{prefixo}411'  # Devolução de venda sujeita a ST
    if cod in ('5101', '6101'):
        return f'{prefixo}201'  # Devolução de venda de produção
    return f'{prefixo}202'      # Devolução de venda de mercadoria adquirida


def _proximo_numero_nfe(empresa, serie: int) -> int:
    ultima = NFe.objects.filter(empresa=empresa, modelo='55', serie=serie).order_by('-numero').first()
    num_db = ultima.numero if ultima else 0
    num_cfg = getattr(empresa, 'ultimo_numero_nfe', 0) or 0
    return max(num_db, num_cfg) + 1


def listar_itens_entrada_devolucao(movimentacao_id: int) -> tuple[MovimentacaoEstoque, NotaEntradaFiscal | None, list[dict]]:
    """Retorna movimentação de entrada, nota fiscal vinculada e lista de itens com impostos para seleção."""
    mov = MovimentacaoEstoque.objects.select_related('pessoa', 'local').get(pk_chave=movimentacao_id)
    nota_entrada = getattr(mov, 'nota_entrada_fiscal', None)
    itens_mov = list(
        mov.itens.select_related('produto__ncm', 'produto__unidade_venda', 'dados_fiscais_entrada').order_by('id')
    )
    lista = []
    for idx, im in enumerate(itens_mov, 1):
        nf_item = getattr(im, 'dados_fiscais_entrada', None)
        qtd = Decimal(str(im.quantidade or 0))
        vr_unit = Decimal(str(im.vr_unitario_liquido or im.vr_unitario_bruto or 0))
        lista.append({
            'item_mov_id': im.id,
            'numero_item': nf_item.numero_item if nf_item else idx,
            'produto_id': im.produto_id,
            'nome': (nf_item.nome_produto if nf_item else im.produto.nome),
            'ncm': (nf_item.ncm if nf_item else (im.produto.ncm.ncm if im.produto.ncm_id else '00000000')),
            'cfop_orig': (nf_item.cfop_entrada if nf_item else (mov.cfop or '1102')),
            'unidade': (nf_item.unidade if nf_item else (im.produto.unidade_venda.simbolo if im.produto.unidade_venda_id else 'UN')),
            'quantidade_max': qtd,
            'valor_unitario': vr_unit,
            'valor_icms': Decimal(str(nf_item.valor_icms if nf_item else 0)),
            'valor_icms_st': Decimal(str(nf_item.valor_icms_st if nf_item else 0)),
            'valor_ipi': Decimal(str(nf_item.valor_ipi if nf_item else 0)),
            'tem_dados_xml': nf_item is not None,
        })
    return mov, nota_entrada, lista


@transaction.atomic
def gerar_nfe_devolucao_compra(
    movimentacao_id: int,
    itens_selecionados: list[dict],
    justificativa: str = '',
    usuario=None,
) -> NFe:
    """
    Gera NF-e de Devolução de Compra (modelo 55, finNFe=4, tipo_operacao=1 Saída)
    para os itens e quantidades selecionadas, espelhando proporcionalmente todos os impostos da entrada
    e baixando o estoque (MovimentacaoEstoque tipo DC).
    """
    if not itens_selecionados:
        raise ValueError('Selecione ao menos um item e quantidade maior que zero para devolver.')

    empresa = Empresa.objects.select_related('pessoa', 'cidade_sede').first()
    if not empresa:
        raise ValueError('Nenhuma empresa cadastrada.')

    mov_orig = MovimentacaoEstoque.objects.select_related('pessoa', 'local').get(pk_chave=movimentacao_id)
    nota_ent = getattr(mov_orig, 'nota_entrada_fiscal', None)
    chave_ref = ''.join(filter(str.isdigit, (nota_ent.chave_nfe if nota_ent else mov_orig.chave_nfe) or ''))
    if len(chave_ref) != 44:
        raise ValueError('A entrada de compra não possui chave NF-e de 44 dígitos para referenciar na devolução.')

    mapa_sel = {}
    for row in itens_selecionados:
        qtd = Decimal(str(row.get('quantidade') or 0))
        if qtd > 0:
            mapa_sel[int(row['item_mov_id'])] = qtd
    if not mapa_sel:
        raise ValueError('Informe uma quantidade maior que zero para pelo menos um item.')

    itens_orig = {
        im.id: im
        for im in mov_orig.itens.select_related('produto__ncm', 'produto__unidade_venda', 'dados_fiscais_entrada').all()
    }

    for item_id, qtd_dev in mapa_sel.items():
        if item_id not in itens_orig:
            raise ValueError(f'Item #{item_id} não pertence a esta entrada.')
        qtd_max = Decimal(str(itens_orig[item_id].quantidade or 0))
        if qtd_dev > qtd_max:
            raise ValueError(
                f'Quantidade a devolver ({qtd_dev}) do item "{itens_orig[item_id].produto.nome}" '
                f'excede a quantidade da nota ({qtd_max}).'
            )

    id_dest = determinar_id_dest(obter_uf_pessoa(empresa.pessoa), obter_uf_pessoa(mov_orig.pessoa))
    local = mov_orig.local or empresa.local_padrao or LocalEstoque.objects.first()

    # Movimentação de Devolução de Compra (DC)
    mov_dev = MovimentacaoEstoque.objects.create(
        pessoa=mov_orig.pessoa,
        tipo_movimento='DC',
        local=local,
        estoque_baixado=True,
        observacao=f'Devolução referente à NF {mov_orig.nro_documento or chave_ref}. {justificativa}'.strip(),
        usuario_criacao=usuario if (usuario and usuario.is_authenticated) else None,
    )

    serie = getattr(empresa, 'serie_nfe', 1) or 1
    numero = _proximo_numero_nfe(empresa, serie)
    cnf = NFeService.gerar_cnf()
    agora = timezone.localtime(timezone.now())
    chave_nova = NFeService.gerar_chave_acesso(
        empresa, agora.year, agora.month, empresa.pessoa.cpf_cnpj, '55', serie, numero, 1, cnf
    )

    info_adic = f'Devolucao total/parcial referente a NF-e chave {chave_ref}.'
    if justificativa:
        info_adic += f' Motivo: {justificativa.strip()}'

    nfe = NFe.objects.create(
        movimentacao=mov_dev,
        empresa=empresa,
        destinatario=mov_orig.pessoa,
        modelo='55',
        serie=serie,
        numero=numero,
        chave_acesso=chave_nova,
        tipo_emissao=1,
        natureza_operacao='DEVOLUCAO DE COMPRA DE MERCADORIA',
        tipo_operacao=1,  # Saída para devolver ao fornecedor
        id_dest=id_dest,
        finalidade=4,  # 4 = Devolução
        chave_nfe_referenciada=chave_ref,
        consumo_final=False,
        presenca_comprador=0,
        status='DIGITACAO',
        informacoes_adicionais=info_adic,
    )

    is_sn = (empresa.crt_nfe or 1) in (1, 2, 4)

    for seq, (item_id, qtd_dev) in enumerate(mapa_sel.items(), 1):
        im_orig = itens_orig[item_id]
        nf_it = getattr(im_orig, 'dados_fiscais_entrada', None)
        prod = im_orig.produto

        qtd_orig = Decimal(str(im_orig.quantidade or 1))
        fator = (qtd_dev / qtd_orig) if qtd_orig > 0 else Decimal('1')
        vr_unit = Decimal(str(nf_it.valor_unitario if nf_it else (im_orig.vr_unitario_liquido or im_orig.vr_unitario_bruto or 0)))
        vr_total = _q2(qtd_dev * vr_unit)

        im_dev = ItemMovimentacaoEstoque.objects.create(
            movimentacao=mov_dev,
            produto=prod,
            local=local,
            quantidade=qtd_dev,
            vr_unitario_bruto=vr_unit,
            vr_unitario_liquido=vr_unit,
            vr_total_bruto=vr_total,
            vr_total_liquido=vr_total,
        )

        # Baixa do estoque (devolução ao fornecedor)
        if local and prod.controla_estoque:
            saldo, _ = SaldoEstoque.objects.get_or_create(produto=prod, local=local, defaults={'quantidade': 0})
            saldo.quantidade = Decimal(str(saldo.quantidade or 0)) - qtd_dev
            saldo.save(update_fields=['quantidade'])

        cfop_dev = _cfop_devolucao_compra(nf_it.cfop_entrada if nf_it else '1102', id_dest)
        cst_orig = (nf_it.cst_icms if nf_it else '') or ''
        csosn_val = ''
        cst_val = ''
        if is_sn:
            # Em devolução no Simples Nacional usa-se CSOSN 900 (Outros) para destacar ICMS/ST quando houver
            csosn_val = '900' if (nf_it and (nf_it.valor_icms > 0 or nf_it.valor_icms_st > 0)) else '102'
        else:
            cst_val = cst_orig[:2].zfill(2) if cst_orig else '00'

        NFeItem.objects.create(
            nfe=nfe,
            item_movimentacao=im_dev,
            produto=prod,
            numero_item=seq,
            codigo_produto=str(prod.codigo or prod.pk_chave)[:60],
            ean=(nf_it.ean if nf_it and nf_it.ean else 'SEM GTIN')[:14],
            nome=(nf_it.nome_produto if nf_it else prod.nome)[:120],
            ncm=(nf_it.ncm if nf_it and nf_it.ncm else (prod.ncm.ncm if prod.ncm_id else '00000000'))[:8],
            cest=(nf_it.cest if nf_it and nf_it.cest else '0000000')[:7],
            cfop=cfop_dev,
            unidade=(nf_it.unidade if nf_it and nf_it.unidade else (prod.unidade_venda.simbolo if prod.unidade_venda_id else 'UN'))[:6],
            quantidade=qtd_dev,
            valor_unitario=vr_unit,
            valor_total=vr_total,
            valor_desconto=_q2(Decimal(str(nf_it.valor_desconto if nf_it else 0)) * fator),
            valor_frete=_q2(Decimal(str(nf_it.valor_frete if nf_it else 0)) * fator),
            valor_seguro=_q2(Decimal(str(nf_it.valor_seguro if nf_it else 0)) * fator),
            valor_outras=_q2(Decimal(str(nf_it.valor_outras if nf_it else 0)) * fator),
            origem=(nf_it.origem if nf_it else '0')[:1],
            cst_icms=cst_val,
            csosn=csosn_val,
            aliquota_icms=Decimal(str(nf_it.aliq_icms if nf_it else 0)),
            base_calculo_icms=_q2(Decimal(str(nf_it.bc_icms if nf_it else 0)) * fator),
            valor_icms=_q2(Decimal(str(nf_it.valor_icms if nf_it else 0)) * fator),
            aliquota_mva=Decimal(str(nf_it.aliq_mva if nf_it else 0)),
            base_calculo_icms_st=_q2(Decimal(str(nf_it.bc_icms_st if nf_it else 0)) * fator),
            aliquota_icms_st=Decimal(str(nf_it.aliq_icms_st if nf_it else 0)),
            valor_icms_st=_q2(Decimal(str(nf_it.valor_icms_st if nf_it else 0)) * fator),
            base_calculo_fcp=_q2(Decimal(str(nf_it.bc_fcp if nf_it else 0)) * fator),
            aliquota_fcp=Decimal(str(nf_it.aliq_fcp if nf_it else 0)),
            valor_fcp=_q2(Decimal(str(nf_it.valor_fcp if nf_it else 0)) * fator),
            base_calculo_fcp_st=_q2(Decimal(str(nf_it.bc_fcp_st if nf_it else 0)) * fator),
            aliquota_fcp_st=Decimal(str(nf_it.aliq_fcp_st if nf_it else 0)),
            valor_fcp_st=_q2(Decimal(str(nf_it.valor_fcp_st if nf_it else 0)) * fator),
            cst_ipi=(nf_it.cst_ipi if nf_it else '99') or '99',
            c_enq_ipi=(nf_it.c_enq_ipi if nf_it else '999') or '999',
            base_calculo_ipi=_q2(Decimal(str(nf_it.bc_ipi if nf_it else 0)) * fator),
            aliquota_ipi=Decimal(str(nf_it.aliq_ipi if nf_it else 0)),
            valor_ipi=_q2(Decimal(str(nf_it.valor_ipi if nf_it else 0)) * fator),
            cst_pis=(nf_it.cst_pis if nf_it else '49') or '49',
            base_calculo_pis=_q2(Decimal(str(nf_it.bc_pis if nf_it else 0)) * fator),
            aliquota_pis=Decimal(str(nf_it.aliq_pis if nf_it else 0)),
            valor_pis=_q2(Decimal(str(nf_it.valor_pis if nf_it else 0)) * fator),
            cst_cofins=(nf_it.cst_cofins if nf_it else '49') or '49',
            base_calculo_cofins=_q2(Decimal(str(nf_it.bc_cofins if nf_it else 0)) * fator),
            aliquota_cofins=Decimal(str(nf_it.aliq_cofins if nf_it else 0)),
            valor_cofins=_q2(Decimal(str(nf_it.valor_cofins if nf_it else 0)) * fator),
        )

    recalcular_totais_nfe(nfe)
    mov_dev.recalcular_totais()
    # Em NF-e de devolução (finNFe=4), o pagamento na tag <pag> deve ser 90 - Sem Pagamento
    NFePagamento.objects.create(nfe=nfe, forma_pagamento='90', valor=Decimal('0.00'))

    if hasattr(empresa, 'ultimo_numero_nfe'):
        empresa.ultimo_numero_nfe = numero
        empresa.save(update_fields=['ultimo_numero_nfe'])

    return nfe


@transaction.atomic
def gerar_nfe_devolucao_venda(
    nfe_origem_id: int,
    itens_selecionados: list[dict],
    justificativa: str = '',
    usuario=None,
) -> NFe:
    """
    Gera NF-e de Devolução de Venda (modelo 55, finNFe=4, tipo_operacao=0 Entrada)
    a partir de uma NF-e/NFC-e de saída, devolvendo somente os itens e quantidades escolhidos.
    """
    if not itens_selecionados:
        raise ValueError('Selecione ao menos um item e quantidade maior que zero para devolver.')

    nfe_orig = NFe.objects.select_related('empresa__pessoa', 'destinatario', 'movimentacao__local').prefetch_related('itens__produto').get(pk=nfe_origem_id)
    if not nfe_orig.destinatario_id:
        raise ValueError('A nota de origem não possui destinatário identificado para emitir NF-e de devolução.')

    mapa_sel = {}
    for row in itens_selecionados:
        qtd = Decimal(str(row.get('quantidade') or 0))
        if qtd > 0:
            mapa_sel[int(row['nfe_item_id'])] = qtd
    if not mapa_sel:
        raise ValueError('Informe uma quantidade maior que zero para pelo menos um item.')

    itens_orig = {it.id: it for it in nfe_orig.itens.all()}
    for item_id, qtd_dev in mapa_sel.items():
        if item_id not in itens_orig:
            raise ValueError(f'Item #{item_id} não pertence a esta nota fiscal.')
        if qtd_dev > Decimal(str(itens_orig[item_id].quantidade or 0)):
            raise ValueError(
                f'Quantidade a devolver ({qtd_dev}) de "{itens_orig[item_id].nome}" '
                f'excede a quantidade da nota ({itens_orig[item_id].quantidade}).'
            )

    empresa = nfe_orig.empresa
    local = (nfe_orig.movimentacao.local if nfe_orig.movimentacao_id else None) or empresa.local_padrao or LocalEstoque.objects.first()

    mov_dev = MovimentacaoEstoque.objects.create(
        pessoa=nfe_orig.destinatario,
        tipo_movimento='DV',
        local=local,
        estoque_baixado=True,
        observacao=f'Devolução de venda ref. NF {nfe_orig.numero}. {justificativa}'.strip(),
        usuario_criacao=usuario if (usuario and usuario.is_authenticated) else None,
    )

    serie = getattr(empresa, 'serie_nfe', 1) or 1
    numero = _proximo_numero_nfe(empresa, serie)
    cnf = NFeService.gerar_cnf()
    agora = timezone.localtime(timezone.now())
    chave_nova = NFeService.gerar_chave_acesso(
        empresa, agora.year, agora.month, empresa.pessoa.cpf_cnpj, '55', serie, numero, 1, cnf
    )

    nfe = NFe.objects.create(
        movimentacao=mov_dev,
        empresa=empresa,
        destinatario=nfe_orig.destinatario,
        modelo='55',
        serie=serie,
        numero=numero,
        chave_acesso=chave_nova,
        tipo_emissao=1,
        natureza_operacao='DEVOLUCAO DE VENDA DE MERCADORIA',
        tipo_operacao=0,  # Entrada (mercadoria retornando do cliente)
        id_dest=nfe_orig.id_dest,
        finalidade=4,
        chave_nfe_referenciada=nfe_orig.chave_acesso,
        consumo_final=nfe_orig.consumo_final,
        presenca_comprador=0,
        status='DIGITACAO',
        informacoes_adicionais=f'Devolucao referente a {nfe_orig.get_modelo_display()} {nfe_orig.numero} (chave {nfe_orig.chave_acesso}). {justificativa}'.strip(),
    )

    for seq, (item_id, qtd_dev) in enumerate(mapa_sel.items(), 1):
        it_o = itens_orig[item_id]
        qtd_o = Decimal(str(it_o.quantidade or 1))
        fator = (qtd_dev / qtd_o) if qtd_o > 0 else Decimal('1')
        vr_total = _q2(qtd_dev * Decimal(str(it_o.valor_unitario or 0)))

        im_dev = ItemMovimentacaoEstoque.objects.create(
            movimentacao=mov_dev,
            produto=it_o.produto,
            local=local,
            quantidade=qtd_dev,
            vr_unitario_bruto=it_o.valor_unitario,
            vr_unitario_liquido=it_o.valor_unitario,
            vr_total_bruto=vr_total,
            vr_total_liquido=vr_total,
        )
        if local and it_o.produto.controla_estoque:
            saldo, _ = SaldoEstoque.objects.get_or_create(produto=it_o.produto, local=local, defaults={'quantidade': 0})
            saldo.quantidade = Decimal(str(saldo.quantidade or 0)) + qtd_dev
            saldo.save(update_fields=['quantidade'])

        NFeItem.objects.create(
            nfe=nfe,
            item_movimentacao=im_dev,
            produto=it_o.produto,
            numero_item=seq,
            codigo_produto=it_o.codigo_produto,
            ean=it_o.ean,
            nome=it_o.nome,
            ncm=it_o.ncm,
            cest=it_o.cest,
            cfop=_cfop_devolucao_venda(it_o.cfop, nfe_orig.id_dest),
            unidade=it_o.unidade,
            quantidade=qtd_dev,
            valor_unitario=it_o.valor_unitario,
            valor_total=vr_total,
            valor_desconto=_q2(it_o.valor_desconto * fator),
            valor_frete=_q2(it_o.valor_frete * fator),
            valor_seguro=_q2(it_o.valor_seguro * fator),
            valor_outras=_q2(it_o.valor_outras * fator),
            origem=it_o.origem,
            cst_icms=it_o.cst_icms,
            csosn=it_o.csosn,
            aliquota_icms=it_o.aliquota_icms,
            base_calculo_icms=_q2(it_o.base_calculo_icms * fator),
            valor_icms=_q2(it_o.valor_icms * fator),
            base_calculo_icms_st=_q2(it_o.base_calculo_icms_st * fator),
            aliquota_icms_st=it_o.aliquota_icms_st,
            valor_icms_st=_q2(it_o.valor_icms_st * fator),
            cst_ipi=it_o.cst_ipi,
            base_calculo_ipi=_q2(it_o.base_calculo_ipi * fator),
            aliquota_ipi=it_o.aliquota_ipi,
            valor_ipi=_q2(it_o.valor_ipi * fator),
            cst_pis=it_o.cst_pis,
            base_calculo_pis=_q2(it_o.base_calculo_pis * fator),
            aliquota_pis=it_o.aliquota_pis,
            valor_pis=_q2(it_o.valor_pis * fator),
            cst_cofins=it_o.cst_cofins,
            base_calculo_cofins=_q2(it_o.base_calculo_cofins * fator),
            aliquota_cofins=it_o.aliquota_cofins,
            valor_cofins=_q2(it_o.valor_cofins * fator),
        )

    recalcular_totais_nfe(nfe)
    mov_dev.recalcular_totais()
    NFePagamento.objects.create(nfe=nfe, forma_pagamento='90', valor=Decimal('0.00'))

    if hasattr(empresa, 'ultimo_numero_nfe'):
        empresa.ultimo_numero_nfe = numero
        empresa.save(update_fields=['ultimo_numero_nfe'])

    return nfe


# =============================================================================
# PACOTE CONTADOR (ZIP MENSAL DE XMLs + RESUMO + E-MAIL)
# =============================================================================

def gerar_pacote_contador_zip(ano: int, mes: int) -> tuple[bytes, dict]:
    """
    Gera arquivo .zip mensal para o Contador contendo todos os XMLs organizados por pasta:
    - 01_NFe_Saida / 02_NFCe_Saida / 03_NFSe_Servicos / 04_Entradas_Compras / 05_Cancelamentos
    - RESUMO_FISCAL_AAAA_MM.csv
    """
    d_ini = date(ano, mes, 1)
    d_fim = date(ano, mes, calendar.monthrange(ano, mes)[1])

    nfes = list(
        NFe.objects.filter(
            data_emissao__date__range=(d_ini, d_fim),
            status__in=['AUTORIZADO', 'CANCELADO'],
        ).select_related('destinatario').order_by('modelo', 'numero')
    )
    nfses = list(
        NFSe.objects.filter(
            data_competencia__range=(d_ini, d_fim),
            status__in=['AUTORIZADO', 'CANCELADO'],
        ).select_related('tomador').order_by('numero_nfse', 'numero_dps')
    )
    entradas = list(
        NotaEntradaFiscal.objects.filter(
            data_emissao__range=(d_ini, d_fim),
        ).select_related('movimentacao__pessoa').order_by('numero')
    )

    buf = io.BytesIO()
    resumo_rows = []
    contagem = {'nfe': 0, 'nfce': 0, 'nfse': 0, 'entradas': 0, 'canceladas': 0}

    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
        for n in nfes:
            xml_txt = n.xml_autorizado or n.xml_enviado or ''
            if n.status == 'CANCELADO':
                contagem['canceladas'] += 1
                if xml_txt:
                    zf.writestr(f'05_Cancelamentos/{n.modelo}_{n.chave_acesso}.xml', xml_txt.encode('utf-8'))
            elif n.modelo == '55':
                contagem['nfe'] += 1
                if xml_txt:
                    zf.writestr(f'01_NFe_Saida/{n.chave_acesso}-nfe.xml', xml_txt.encode('utf-8'))
            else:
                contagem['nfce'] += 1
                if xml_txt:
                    zf.writestr(f'02_NFCe_Saida/{n.chave_acesso}-nfce.xml', xml_txt.encode('utf-8'))

            resumo_rows.append([
                f'NF-e {n.modelo}',
                f'{n.serie}/{n.numero}',
                n.data_emissao.strftime('%d/%m/%Y'),
                n.destinatario.nome if n.destinatario_id else 'Consumidor Final',
                n.chave_acesso,
                n.get_status_display(),
                f'{n.valor_total:.2f}',
                f'{n.valor_icms:.2f}',
                f'{n.valor_ibs:.2f}',
                f'{n.valor_cbs:.2f}',
            ])

        for ns in nfses:
            xml_txt = ns.xml_oficial
            pasta = '05_Cancelamentos' if ns.status == 'CANCELADO' else '03_NFSe_Servicos'
            if ns.status == 'CANCELADO':
                contagem['canceladas'] += 1
            else:
                contagem['nfse'] += 1
            if xml_txt:
                nome_arq = ns.chave_acesso or ns.id_dps
                zf.writestr(f'{pasta}/{nome_arq}-nfse.xml', xml_txt.encode('utf-8'))

            resumo_rows.append([
                'NFS-e',
                ns.numero_nfse or f'DPS {ns.numero_dps}',
                ns.data_competencia.strftime('%d/%m/%Y'),
                ns.tomador.nome,
                ns.chave_acesso or ns.id_dps,
                ns.get_status_display(),
                f'{ns.valor_servicos:.2f}',
                f'{ns.valor_iss:.2f}',
                f'{ns.valor_ibs:.2f}',
                f'{ns.valor_cbs:.2f}',
            ])

        for ent in entradas:
            contagem['entradas'] += 1
            if ent.xml_completo:
                zf.writestr(f'04_Entradas_Compras/{ent.chave_nfe}-entrada.xml', ent.xml_completo.encode('utf-8'))
            forn_nome = ent.movimentacao.pessoa.nome if (ent.movimentacao_id and ent.movimentacao.pessoa_id) else 'Fornecedor'
            resumo_rows.append([
                'Entrada NF-e',
                f'{ent.serie}/{ent.numero}',
                ent.data_emissao.strftime('%d/%m/%Y') if ent.data_emissao else '',
                forn_nome,
                ent.chave_nfe,
                'Importada',
                f'{ent.valor_nf:.2f}',
                f'{ent.valor_icms:.2f}',
                f'{ent.valor_ibs:.2f}',
                f'{ent.valor_cbs:.2f}',
            ])

        # Planilha resumo CSV dentro do ZIP
        csv_buf = io.StringIO()
        csv_buf.write('\ufeff')
        w = csv.writer(csv_buf, delimiter=';')
        w.writerow(['Tipo', 'Série/Número', 'Data', 'Participante', 'Chave/ID', 'Status', 'Valor Total', 'ICMS / ISS', 'IBS', 'CBS'])
        w.writerows(resumo_rows)
        zf.writestr(f'RESUMO_FISCAL_{ano:04d}_{mes:02d}.csv', csv_buf.getvalue().encode('utf-8'))

    contagem['total_documentos'] = len(resumo_rows)
    return buf.getvalue(), contagem


def enviar_pacote_contador_email(ano: int, mes: int, email_contador: str) -> dict:
    destino = (email_contador or '').strip()
    if not destino:
        raise ValueError('Informe o e-mail do contador.')

    empresa = Empresa.objects.first()
    nome_emp = (empresa.nome_fantasia or empresa.razao_social) if empresa else 'Empresa'
    zip_bytes, stats = gerar_pacote_contador_zip(ano, mes)

    email = EmailMessage(
        subject=f'Pacote Fiscal {mes:02d}/{ano:04d} - {nome_emp}',
        body=(
            f'Prezado(a),\n\n'
            f'Segue em anexo o Pacote Fiscal de {mes:02d}/{ano:04d} de {nome_emp}:\n'
            f'- NF-e (55): {stats["nfe"]}\n'
            f'- NFC-e (65): {stats["nfce"]}\n'
            f'- NFS-e (Serviços): {stats["nfse"]}\n'
            f'- Entradas (Compras): {stats["entradas"]}\n'
            f'- Canceladas: {stats["canceladas"]}\n\n'
            f'Atenciosamente,\n{nome_emp}'
        ),
        from_email=getattr(settings, 'DEFAULT_FROM_EMAIL', None),
        to=[destino],
    )
    email.attach(f'Pacote_Fiscal_{ano:04d}_{mes:02d}.zip', zip_bytes, 'application/zip')
    email.send(fail_silently=False)
    return stats
