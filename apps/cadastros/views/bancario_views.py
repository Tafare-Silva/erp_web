"""
Views do módulo Financeiro Avançado:
- Dados Bancários (Contas Bancárias + Credenciais API de Boleto + Lançamentos Manuais)
- Conciliação Bancária (OFX, CSV, Matching Automático e Conciliação Manual)
- Boletos Bancários via API (Emissão avulsa e via Contas a Receber, PDF FEBRABAN, Consulta, Liquidação e Cancelamento)
"""

from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.cadastros.models import (
    AgenciaBancaria,
    Banco,
    BoletoBancario,
    ContaBancaria,
    ExtratoBancarioItem,
    MovimentacaoBancaria,
    Pessoa,
    TituloFinanceiro,
)
from apps.cadastros.services.bancario import (
    conciliar_item_extrato,
    executar_conciliacao_automatica,
    importar_extrato_arquivo,
)
from apps.cadastros.services.boletos import BoletoService, gerar_boleto_pdf
from apps.fiscal.security import criptografar_segredo


def _dec(val, default='0'):
    try:
        s = str(val if val is not None else default).strip().replace(',', '.')
        return Decimal(s) if s else Decimal(default)
    except (InvalidOperation, ValueError):
        return Decimal(default)


BANCOS_BR_PADRAO = [
    (1, 'Banco do Brasil'),
    (33, 'Santander'),
    (41, 'Banrisul'),
    (77, 'Banco Inter'),
    (104, 'Caixa Econômica Federal'),
    (208, 'BTG Pactual'),
    (237, 'Bradesco'),
    (260, 'Nubank'),
    (290, 'PagBank / PagSeguro'),
    (323, 'Mercado Pago'),
    (341, 'Itaú Unibanco'),
    (403, 'Cora SCD'),
    (422, 'Banco Safra'),
    (461, 'Asaas I.P.'),
    (748, 'Sicredi'),
    (756, 'Sicoob'),
]


def _garantir_bancos_padrao():
    existentes = set(Banco.objects.values_list('codigo_banco', flat=True))
    novos = [
        Banco(codigo_banco=cod, nome=nome)
        for cod, nome in BANCOS_BR_PADRAO
        if cod not in existentes
    ]
    if novos:
        Banco.objects.bulk_create(novos, ignore_conflicts=True)


# =============================================================================
# 1. DADOS BANCÁRIOS (CONTAS BANCÁRIAS + LANÇAMENTOS)
# =============================================================================

@login_required
def contas_bancarias_hub(request):
    _garantir_bancos_padrao()
    contas = ContaBancaria.objects.select_related('agencia__banco').order_by('inativo', 'agencia__banco__nome', 'conta')
    saldo_total = sum((c.saldo_atual for c in contas if not c.inativo), Decimal('0.00'))
    bancos_db = list(Banco.objects.order_by('codigo_banco').values_list('codigo_banco', 'nome'))

    return render(request, 'cadastros/financeiro/contas_bancarias.html', {
        'contas': contas,
        'saldo_total': saldo_total,
        'bancos_padrao': bancos_db or BANCOS_BR_PADRAO,
        'tipos_conta': ContaBancaria.TIPO_CONTA_CHOICES,
        'provedores_boleto': ContaBancaria.PROVEDOR_BOLETO_CHOICES,
        'ambientes_boleto': ContaBancaria.AMBIENTE_BOLETO_CHOICES,
        'hoje': date.today().isoformat(),
    })


@login_required
@require_POST
@transaction.atomic
def conta_bancaria_salvar(request):
    pk = request.POST.get('pk') or None
    conta = get_object_or_404(ContaBancaria, pk=pk) if pk else ContaBancaria()

    try:
        cod_banco = int(request.POST.get('codigo_banco') or 77)
        nome_banco = (request.POST.get('nome_banco') or '').strip()
        if not nome_banco:
            nome_banco = dict(BANCOS_BR_PADRAO).get(cod_banco, f'Banco {cod_banco:03d}')
        num_ag = int(''.join(filter(str.isdigit, request.POST.get('agencia_numero') or '1')) or '1')
        dig_ag = (request.POST.get('agencia_digito') or '').strip()[:1]
        num_cc = int(''.join(filter(str.isdigit, request.POST.get('conta_numero') or '0')) or '0')
        dig_cc = (request.POST.get('conta_digito') or '').strip()[:2]
        if num_cc <= 0:
            raise ValueError('Informe o número da conta bancária.')
    except ValueError as exc:
        messages.error(request, f'Dados bancários inválidos: {exc}')
        return redirect('cadastros:contas_bancarias_hub')

    banco, _ = Banco.objects.get_or_create(
        codigo_banco=cod_banco,
        defaults={'nome': nome_banco[:100]},
    )
    agencia, _ = AgenciaBancaria.objects.get_or_create(
        banco=banco,
        agencia=num_ag,
        defaults={'digito': dig_ag or None, 'nome_agencia': f'Agência {num_ag}'},
    )

    conta.agencia = agencia
    conta.conta = num_cc
    conta.digito = dig_cc or None
    conta.tipo_conta_bancaria = request.POST.get('tipo_conta_bancaria') or 'CC'
    conta.nome_conta = (request.POST.get('nome_conta') or '').strip()[:100] or f'{banco.nome} {num_cc}'
    conta.saldo_inicial = _dec(request.POST.get('saldo_inicial'), '0')
    conta.carteira = (request.POST.get('carteira') or '').strip()[:3] or None
    conta.convenio = (request.POST.get('convenio') or '').strip()[:20] or None
    conta.chave_pix = (request.POST.get('chave_pix') or '').strip()[:140]
    conta.provedor_boleto = request.POST.get('provedor_boleto') or 'SIMULADO'
    conta.ambiente_boleto = request.POST.get('ambiente_boleto') or 'H'
    conta.api_client_id = (request.POST.get('api_client_id') or '').strip()[:255]
    conta.multa_padrao = max(Decimal('0.00'), _dec(request.POST.get('multa_padrao'), '2'))
    conta.juros_padrao = max(Decimal('0.00'), _dec(request.POST.get('juros_padrao'), '1'))
    conta.instrucoes_boleto = (request.POST.get('instrucoes_boleto') or '').strip()

    # Segredos criptografados (só sobrescreve se o usuário preencheu)
    secret_raw = (request.POST.get('api_client_secret') or '').strip()
    if secret_raw:
        conta.api_client_secret = criptografar_segredo(secret_raw)
    token_raw = (request.POST.get('api_token_chave') or '').strip()
    if token_raw:
        conta.api_token_chave = criptografar_segredo(token_raw)
    cert_pem = (request.POST.get('api_certificado_pem') or '').strip()
    if cert_pem:
        conta.api_certificado_pem = cert_pem
    key_pem = (request.POST.get('api_chave_privada_pem') or '').strip()
    if key_pem:
        conta.api_chave_privada_pem = criptografar_segredo(key_pem)

    conta.inativo = request.POST.get('ativo', 'on') not in ('on', '1', 'true', 'True')
    conta.save()
    conta.recalcular_saldo()

    messages.success(request, f'Conta bancária "{conta}" salva com sucesso!')
    return redirect('cadastros:contas_bancarias_hub')


@login_required
@require_POST
@transaction.atomic
def conta_bancaria_lancamento(request):
    """Lançamento manual de crédito/débito no Livro Banco."""
    conta = get_object_or_404(ContaBancaria, pk=request.POST.get('conta_bancaria_id'))
    tipo = request.POST.get('tipo') if request.POST.get('tipo') in ('C', 'D') else 'C'
    valor = _dec(request.POST.get('valor'), '0')
    if valor <= 0:
        messages.error(request, 'Informe um valor maior que zero.')
        return redirect('cadastros:conciliacao_bancaria')

    dt_str = request.POST.get('data_movimento') or ''
    try:
        dt_mov = datetime.strptime(dt_str[:10], '%Y-%m-%d').date() if dt_str else date.today()
    except ValueError:
        dt_mov = date.today()

    descricao = (request.POST.get('descricao') or '').strip() or ('Crédito manual' if tipo == 'C' else 'Débito manual')
    documento = (request.POST.get('documento') or '').strip()[:80]

    MovimentacaoBancaria.objects.create(
        conta_bancaria=conta,
        data_movimento=dt_mov,
        tipo=tipo,
        valor=valor,
        descricao=descricao[:255],
        documento=documento,
        usuario=request.user,
    )
    conta.recalcular_saldo()
    messages.success(request, f'Lançamento registrado em {conta}!')
    next_url = request.POST.get('next')
    if next_url:
        return redirect(next_url)
    return redirect(f'/cadastros/financeiro/conciliacao/?conta={conta.id}')


# =============================================================================
# 2. CONCILIAÇÃO BANCÁRIA (OFX, CSV E MANUAL)
# =============================================================================

@login_required
def conciliacao_bancaria(request):
    contas = list(ContaBancaria.objects.select_related('agencia__banco').filter(inativo=False).order_by('agencia__banco__nome', 'conta'))
    conta_id = request.GET.get('conta')
    conta_sel = None
    if conta_id:
        conta_sel = next((c for c in contas if str(c.id) == str(conta_id)), None)
    if conta_sel is None and contas:
        conta_sel = contas[0]

    itens_extrato = []
    movimentacoes = []
    movs_abertas = []
    total_pendentes_ext = 0
    total_conciliados = 0

    if conta_sel:
        itens_extrato = list(
            ExtratoBancarioItem.objects.filter(conta_bancaria=conta_sel)
            .select_related('movimentacao_bancaria')
            .order_by('status', '-data_lancamento', '-pk_chave')[:150]
        )
        movimentacoes = list(
            MovimentacaoBancaria.objects.filter(conta_bancaria=conta_sel)
            .select_related('titulo_financeiro')
            .order_by('-data_movimento', '-pk_chave')[:150]
        )
        movs_abertas = [m for m in movimentacoes if not m.conciliado]
        total_pendentes_ext = sum(1 for i in itens_extrato if i.status == 'PENDENTE')
        total_conciliados = sum(1 for m in movimentacoes if m.conciliado)

    return render(request, 'cadastros/financeiro/conciliacao_bancaria.html', {
        'contas': contas,
        'conta_sel': conta_sel,
        'itens_extrato': itens_extrato,
        'movimentacoes': movimentacoes,
        'movs_abertas': movs_abertas,
        'total_pendentes_ext': total_pendentes_ext,
        'total_conciliados': total_conciliados,
        'hoje': date.today().isoformat(),
    })


@login_required
@require_POST
def conciliacao_importar_extrato(request):
    conta = get_object_or_404(ContaBancaria, pk=request.POST.get('conta_bancaria_id'))
    arquivo = request.FILES.get('arquivo_extrato')
    if not arquivo:
        messages.error(request, 'Selecione um arquivo OFX ou CSV.')
        return redirect(f'/cadastros/financeiro/conciliacao/?conta={conta.id}')

    try:
        res = importar_extrato_arquivo(conta, arquivo.name, arquivo.read())
        auto = executar_conciliacao_automatica(conta)
        messages.success(
            request,
            f'Extrato importado: {res["importados"]} novo(s) lançamento(s)'
            + (f', {res["duplicados"]} já existia(m)' if res['duplicados'] else '')
            + f'. Conciliação automática casou {auto} lançamento(s)!'
        )
    except Exception as exc:
        messages.error(request, f'Erro ao importar extrato: {exc}')
    return redirect(f'/cadastros/financeiro/conciliacao/?conta={conta.id}')


@login_required
@require_POST
def conciliacao_executar_auto(request):
    conta = get_object_or_404(ContaBancaria, pk=request.POST.get('conta_bancaria_id'))
    qtd = executar_conciliacao_automatica(conta)
    if qtd:
        messages.success(request, f'Conciliação automática concluiu {qtd} lançamento(s)!')
    else:
        messages.info(request, 'Nenhum par exato adicional encontrado automaticamente.')
    return redirect(f'/cadastros/financeiro/conciliacao/?conta={conta.id}')


@login_required
@require_POST
def conciliacao_item_acao(request, pk):
    ext_item = get_object_or_404(ExtratoBancarioItem, pk_chave=pk)
    acao = request.POST.get('acao')
    conta_id = ext_item.conta_bancaria_id
    try:
        if acao == 'criar':
            conciliar_item_extrato(ext_item, criar_lancamento=True, usuario=request.user)
            messages.success(request, f'Lançamento criado no ERP e conciliado ({ext_item.descricao[:40]}).')
        elif acao == 'vincular':
            mov_id = request.POST.get('movimentacao_id')
            conciliar_item_extrato(ext_item, movimentacao_id=mov_id, usuario=request.user)
            messages.success(request, 'Item do extrato vinculado e conciliado com sucesso!')
        elif acao == 'ignorar':
            ext_item.status = 'IGNORADO'
            ext_item.save(update_fields=['status'])
            messages.info(request, 'Item do extrato marcado como ignorado.')
    except Exception as exc:
        messages.error(request, f'Erro ao conciliar item: {exc}')
    return redirect(f'/cadastros/financeiro/conciliacao/?conta={conta_id}')


@login_required
@require_POST
def conciliacao_mov_toggle(request, pk):
    mov = get_object_or_404(MovimentacaoBancaria, pk_chave=pk)
    mov.conciliado = not mov.conciliado
    mov.data_conciliacao = timezone.now() if mov.conciliado else None
    mov.save(update_fields=['conciliado', 'data_conciliacao'])
    return redirect(f'/cadastros/financeiro/conciliacao/?conta={mov.conta_bancaria_id}')


# =============================================================================
# 3. BOLETOS BANCÁRIOS (API MULTI-BANCO + PDF FEBRABAN)
# =============================================================================

@login_required
def boletos_list(request):
    status = request.GET.get('status', '').strip()
    q = request.GET.get('q', '').strip()

    qs = BoletoBancario.objects.select_related('conta_bancaria__agencia__banco', 'pagador', 'titulo_financeiro')
    if status:
        qs = qs.filter(status=status)
    if q:
        qs = qs.filter(pagador__nome__icontains=q) | qs.filter(nosso_numero__icontains=q) | qs.filter(seu_numero__icontains=q)

    boletos = list(qs.order_by('-criado_em')[:150])
    contas = ContaBancaria.objects.select_related('agencia__banco').filter(inativo=False).exclude(provedor_boleto='NENHUM')
    clientes = Pessoa.objects.filter(inativo=False, cliente=True).order_by('nome')[:300]
    titulos_abertos = TituloFinanceiro.objects.filter(
        tipo='R', situacao__in=['ABERTO', 'ATRASADO', 'PARCIAL']
    ).select_related('pessoa').order_by('data_vencimento')[:100]

    return render(request, 'cadastros/financeiro/boletos_list.html', {
        'boletos': boletos,
        'contas': contas,
        'clientes': clientes,
        'titulos_abertos': titulos_abertos,
        'status_filtro': status,
        'q': q,
        'hoje': date.today().isoformat(),
    })


@login_required
@require_POST
def boleto_emitir(request):
    """Emite boleto via API (avulso ou vinculado a um Título a Receber)."""
    conta = get_object_or_404(ContaBancaria, pk=request.POST.get('conta_bancaria_id'))
    titulo_id = request.POST.get('titulo_id') or None
    titulo = get_object_or_404(TituloFinanceiro, pk_chave=titulo_id) if titulo_id else None

    if titulo:
        pagador = titulo.pessoa
        valor = _dec(request.POST.get('valor_nominal'), str(titulo.valor_saldo or titulo.valor_documento))
        dt_str = request.POST.get('data_vencimento') or ''
        venc = datetime.strptime(dt_str[:10], '%Y-%m-%d').date() if dt_str else titulo.data_vencimento
        seu_num = titulo.numero_documento
    else:
        pagador = get_object_or_404(Pessoa, pk=request.POST.get('pagador_id'))
        valor = _dec(request.POST.get('valor_nominal'), '0')
        dt_str = request.POST.get('data_vencimento') or ''
        venc = datetime.strptime(dt_str[:10], '%Y-%m-%d').date() if dt_str else date.today()
        seu_num = (request.POST.get('seu_numero') or '').strip()

    try:
        boleto = BoletoService.emitir_boleto(
            conta_bancaria=conta,
            pagador=pagador,
            valor_nominal=valor,
            data_vencimento=venc,
            titulo_financeiro=titulo,
            seu_numero=seu_num,
            usuario=request.user,
        )
        messages.success(request, f'Boleto #{boleto.nosso_numero} emitido com sucesso ({boleto.get_status_display()})!')
    except Exception as exc:
        messages.error(request, f'Erro ao emitir boleto: {exc}')

    next_url = request.POST.get('next')
    if next_url:
        return redirect(next_url)
    return redirect('cadastros:boletos_list')


@login_required
def boleto_pdf(request, pk):
    boleto = get_object_or_404(BoletoBancario.objects.select_related('conta_bancaria__agencia__banco', 'pagador'), pk_chave=pk)
    if boleto.url_boleto_externo and request.GET.get('local') != '1':
        return redirect(boleto.url_boleto_externo)
    pdf_bytes = gerar_boleto_pdf(boleto)
    resp = HttpResponse(pdf_bytes, content_type='application/pdf')
    resp['Content-Disposition'] = f'inline; filename="boleto_{boleto.nosso_numero}.pdf"'
    return resp


@login_required
@require_POST
def boleto_consultar(request, pk):
    boleto = get_object_or_404(BoletoBancario, pk_chave=pk)
    try:
        BoletoService.consultar_status(boleto, usuario=request.user)
        messages.success(request, f'Boleto #{boleto.nosso_numero} consultado: {boleto.mensagem_retorno}')
    except Exception as exc:
        messages.error(request, f'Erro ao consultar boleto: {exc}')
    return redirect('cadastros:boletos_list')


@login_required
@require_POST
def boleto_liquidar(request, pk):
    boleto = get_object_or_404(BoletoBancario, pk_chave=pk)
    try:
        BoletoService.liquidar_boleto(boleto, usuario=request.user)
        messages.success(request, f'Boleto #{boleto.nosso_numero} liquidado! Título baixado e saldo bancário atualizado.')
    except Exception as exc:
        messages.error(request, f'Erro ao liquidar boleto: {exc}')
    return redirect('cadastros:boletos_list')


@login_required
@require_POST
def boleto_cancelar(request, pk):
    boleto = get_object_or_404(BoletoBancario, pk_chave=pk)
    try:
        BoletoService.cancelar_boleto(boleto)
        messages.success(request, f'Boleto #{boleto.nosso_numero} cancelado.')
    except Exception as exc:
        messages.error(request, f'Erro ao cancelar boleto: {exc}')
    return redirect('cadastros:boletos_list')
