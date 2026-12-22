"""
PWA (manifest.json, Service Worker, página offline) e App Mobile Profissional (/m/)
para Condicional com câmera, Força de Vendas/Pedido, OS com foto, Financeiro e Dashboard.
"""

import json
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from urllib.parse import quote

from decouple import config
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Q, Sum
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.cadastros.models import (
    ContaBancaria,
    Empresa,
    ItemMovimentacaoEstoque,
    LocalEstoque,
    MovimentacaoEstoque,
    Pessoa,
    Produto,
    TipoPagamento,
    TituloFinanceiro,
)
from apps.core.security_audit import (
    obter_permissoes_usuario,
    registrar_auditoria,
    validar_desconto_usuario,
)
from apps.core.views_portal import gerar_token_portal
from apps.servicos.models import (
    ItemOrdemServico,
    OrdemServico,
    OrdemServicoAnexo,
    PedidoVenda,
)
from apps.servicos.services.numeracao import proximo_numero


def _dec(val, default='0'):
    try:
        return Decimal(str(val).replace(',', '.').strip())
    except (InvalidOperation, ValueError, TypeError):
        return Decimal(default)


def _bloquear_sem_permissao(request, modulo_nome):
    registrar_auditoria(
        acao='ACESSO_NEGADO',
        modulo=modulo_nome,
        descricao=f'Acesso mobile negado ao módulo {modulo_nome} ({request.path}).',
    )
    messages.error(request, f'Seu perfil não tem permissão para acessar {modulo_nome}.')
    return redirect('core:mobile_home')


# ===================== INFRAESTRUTURA PWA =====================

def manifest_json_view(request):
    brand_name = config('BRAND_NAME', default='Blanjos Sistemas')
    short_name = config('BRAND_SHORT_NAME', default='') or brand_name.replace(' Sistemas', '').strip() or 'Blanjos'
    data = {
        'name': f'{brand_name} ERP',
        'short_name': short_name[:12],
        'description': 'ERP Mobile: Condicional com câmera, Força de Vendas, OS com foto e Financeiro.',
        'start_url': '/m/',
        'scope': '/',
        'display': 'standalone',
        'orientation': 'portrait-primary',
        'background_color': '#F1F5F9',
        'theme_color': '#0F1E36',
        'lang': 'pt-BR',
        'icons': [
            {
                'src': '/static/img/icon-192.png',
                'sizes': '192x192',
                'type': 'image/png',
                'purpose': 'any maskable',
            },
            {
                'src': '/static/img/icon-512.png',
                'sizes': '512x512',
                'type': 'image/png',
                'purpose': 'any maskable',
            },
        ],
    }
    return HttpResponse(
        json.dumps(data, ensure_ascii=False),
        content_type='application/manifest+json; charset=utf-8',
    )


def service_worker_view(request):
    js = """
const CACHE_NAME = 'blanjos-pwa-v1';
const OFFLINE_URL = '/offline/';
const PRECACHE_URLS = [
    OFFLINE_URL,
    '/static/img/logo_blanjos.png',
    '/static/img/icon-192.png',
    '/static/img/icon-512.png'
];

self.addEventListener('install', (event) => {
    event.waitUntil(
        caches.open(CACHE_NAME).then((cache) => cache.addAll(PRECACHE_URLS)).then(() => self.skipWaiting())
    );
});

self.addEventListener('activate', (event) => {
    event.waitUntil(
        caches.keys().then((keys) =>
            Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
        ).then(() => self.clients.claim())
    );
});

self.addEventListener('fetch', (event) => {
    if (event.request.method !== 'GET') return;
    const url = new URL(event.request.url);
    if (url.origin !== self.location.origin) return;

    if (event.request.mode === 'navigate') {
        event.respondWith(
            fetch(event.request).catch(() => caches.match(OFFLINE_URL))
        );
        return;
    }

    if (url.pathname.startsWith('/static/')) {
        event.respondWith(
            caches.match(event.request).then((cached) => {
                return cached || fetch(event.request).then((resp) => {
                    const clone = resp.clone();
                    caches.open(CACHE_NAME).then((cache) => cache.put(event.request, clone));
                    return resp;
                });
            })
        );
    }
});
""".strip()
    resp = HttpResponse(js, content_type='application/javascript; charset=utf-8')
    resp['Service-Worker-Allowed'] = '/'
    resp['Cache-Control'] = 'no-cache'
    return resp


def offline_view(request):
    return render(request, 'mobile/offline.html')


# ===================== HOME MOBILE + GRÁFICOS =====================

@login_required
def mobile_home_view(request):
    perms = obter_permissoes_usuario(request.user)
    hoje = timezone.localdate()
    inicio_mes = hoje.replace(day=1)

    empresa = Empresa.objects.select_related('pessoa').first()

    # Vendas (só exibe se pode_comercial ou pode_financeiro)
    vendas_hoje = Decimal('0')
    vendas_mes = Decimal('0')
    chart_vendas = json.dumps({'labels': [], 'valores': []})
    if perms['pode_comercial'] or perms['pode_financeiro']:
        vendas_hoje = abs(MovimentacaoEstoque.objects.filter(
            tipo_movimento='VE', data=hoje
        ).aggregate(t=Sum('vr_total_liquido'))['t'] or Decimal('0'))
        vendas_mes = abs(MovimentacaoEstoque.objects.filter(
            tipo_movimento='VE', data__gte=inicio_mes, data__lte=hoje
        ).aggregate(t=Sum('vr_total_liquido'))['t'] or Decimal('0'))

        inicio_7d = hoje - timedelta(days=6)
        por_dia = (
            MovimentacaoEstoque.objects
            .filter(tipo_movimento='VE', data__gte=inicio_7d, data__lte=hoje)
            .values('data')
            .annotate(total=Sum('vr_total_liquido'))
        )
        mapa = {r['data']: abs(r['total'] or 0) for r in por_dia}
        labels, vals = [], []
        for i in range(7):
            d = inicio_7d + timedelta(days=i)
            labels.append(d.strftime('%d/%m'))
            vals.append(float(mapa.get(d, 0)))
        chart_vendas = json.dumps({'labels': labels, 'valores': vals})

    # Financeiro (somente se pode_financeiro)
    saldo_bancos = Decimal('0')
    receber_hoje = Decimal('0')
    pagar_hoje = Decimal('0')
    if perms['pode_financeiro']:
        saldo_bancos = ContaBancaria.objects.aggregate(t=Sum('saldo_atual'))['t'] or Decimal('0')
        receber_hoje = TituloFinanceiro.objects.filter(
            tipo='R', situacao__in=['ABERTO', 'ATRASADO', 'PARCIAL'], data_vencimento=hoje
        ).aggregate(t=Sum('valor_saldo'))['t'] or Decimal('0')
        pagar_hoje = TituloFinanceiro.objects.filter(
            tipo='P', situacao__in=['ABERTO', 'ATRASADO', 'PARCIAL'], data_vencimento=hoje
        ).aggregate(t=Sum('valor_saldo'))['t'] or Decimal('0')

    # OS Abertas
    os_abertas = 0
    if perms['pode_os']:
        os_abertas = OrdemServico.objects.exclude(situacao__in=['ENTREGUE', 'CANCELADA']).count()

    return render(request, 'mobile/home.html', {
        'aba_ativa': 'home',
        'empresa': empresa,
        'hoje': hoje,
        'vendas_hoje': vendas_hoje,
        'vendas_mes': vendas_mes,
        'saldo_bancos': saldo_bancos,
        'receber_hoje': receber_hoje,
        'pagar_hoje': pagar_hoje,
        'os_abertas': os_abertas,
        'chart_vendas': chart_vendas,
    })


# ===================== CONDICIONAL MOBILE (CÂMERA) =====================

@login_required
def mobile_condicional_view(request):
    perms = obter_permissoes_usuario(request.user)
    if not perms['pode_comercial']:
        return _bloquear_sem_permissao(request, 'COMERCIAL')

    vendedores = Pessoa.objects.filter(
        Q(vendedor=True) | Q(funcionario=True, detalhes_funcionario__e_vendedor=True)
    ).distinct().order_by('nome')[:50]
    clientes = Pessoa.objects.filter(cliente=True, inativo=False).order_by('nome')[:100]

    return render(request, 'mobile/condicional.html', {
        'aba_ativa': 'vendas',
        'vendedores': vendedores,
        'clientes': clientes,
    })


# ===================== FORÇA DE VENDAS / PEDIDO MOBILE =====================

@login_required
def mobile_pedido_view(request):
    perms = obter_permissoes_usuario(request.user)
    if not perms['pode_comercial']:
        return _bloquear_sem_permissao(request, 'COMERCIAL')

    if request.method == 'POST':
        try:
            payload = json.loads(request.body.decode('utf-8'))
            cliente_id = payload.get('cliente_id')
            vendedor_id = payload.get('vendedor_id') or None
            forma_id = payload.get('forma_pagamento_id') or None
            condicao = payload.get('condicao_pagamento') or 'AV'
            desconto_geral = max(Decimal('0.00'), _dec(payload.get('desconto_total'), '0'))
            obs = (payload.get('observacoes') or '').strip()
            itens_raw = payload.get('itens') or []

            if not cliente_id:
                return JsonResponse({'erro': 'Selecione um cliente.'}, status=400)
            if not itens_raw:
                return JsonResponse({'erro': 'Adicione pelo menos um produto ao pedido.'}, status=400)

            cliente = get_object_or_404(Pessoa, pk=cliente_id)
            vendedor = Pessoa.objects.filter(pk=vendedor_id).first() if vendedor_id else None
            forma = TipoPagamento.objects.filter(pk=forma_id).first() if forma_id else None
            local = LocalEstoque.objects.filter(ativo=True).first() or LocalEstoque.objects.first()

            bruto = Decimal('0.00')
            for row in itens_raw:
                qtd = max(Decimal('0.01'), _dec(row.get('quantidade'), '1'))
                preco = max(Decimal('0.00'), _dec(row.get('preco'), '0'))
                bruto += qtd * preco

            ok_desc, msg_desc = validar_desconto_usuario(request.user, bruto, desconto_geral)
            if not ok_desc:
                return JsonResponse({'erro': msg_desc}, status=403)

            with transaction.atomic():
                mov = MovimentacaoEstoque.objects.create(
                    pessoa=cliente,
                    vendedor=vendedor,
                    tipo_movimento='VE',
                    local=local,
                    vr_desconto=desconto_geral,
                    observacao=obs or 'Pedido Força de Vendas Mobile',
                    usuario_criacao=request.user,
                )
                pedido = PedidoVenda.objects.create(
                    movimentacao=mov,
                    forma_pagamento=forma,
                    condicao_pagamento=condicao,
                    observacoes=obs,
                )
                for row in itens_raw:
                    prod = get_object_or_404(Produto, pk_chave=row['produto_id'])
                    qtd = max(Decimal('0.01'), _dec(row.get('quantidade'), '1'))
                    v_unit = max(Decimal('0.00'), _dec(row.get('preco'), str(prod.preco_venda)))
                    ItemMovimentacaoEstoque.objects.create(
                        movimentacao=mov,
                        produto=prod,
                        local=prod.local_padrao or local,
                        quantidade=-qtd,
                        vr_unitario_bruto=v_unit,
                        vr_unitario_liquido=v_unit,
                        vr_desconto_total=Decimal('0.00'),
                        vr_acrescimo_total=Decimal('0.00'),
                        observacao=f'Pedido Mobile #{pedido.pk_chave}',
                    )
                mov.recalcular_totais()
                mov.save(update_fields=['vr_total_bruto', 'vr_total_liquido'])

            return JsonResponse({
                'sucesso': True,
                'pedido_id': pedido.pk_chave,
                'numero': pedido.numero_formatado,
                'redirect_url': reverse('servicos:pedido_detail', args=[pedido.pk_chave]),
            })
        except Exception as exc:
            return JsonResponse({'erro': str(exc)}, status=500)

    vendedores = Pessoa.objects.filter(
        Q(vendedor=True) | Q(funcionario=True, detalhes_funcionario__e_vendedor=True)
    ).distinct().order_by('nome')[:50]
    clientes = Pessoa.objects.filter(cliente=True, inativo=False).order_by('nome')[:100]
    formas = TipoPagamento.objects.filter(ativo=True).order_by('tipo_pagamento')

    return render(request, 'mobile/pedido.html', {
        'aba_ativa': 'vendas',
        'vendedores': vendedores,
        'clientes': clientes,
        'formas': formas,
    })


# ===================== OS MOBILE COM FOTO PELA CÂMERA =====================

@login_required
def mobile_os_list_view(request):
    perms = obter_permissoes_usuario(request.user)
    if not perms['pode_os']:
        return _bloquear_sem_permissao(request, 'SERVICOS')

    if request.method == 'POST':
        try:
            cliente_id = request.POST.get('pessoa')
            defeito = (request.POST.get('defeito_relatado') or '').strip()
            if not cliente_id or not defeito:
                messages.error(request, 'Informe o cliente e o defeito relatado.')
            else:
                cliente = get_object_or_404(Pessoa, pk=cliente_id)
                ordem = OrdemServico.objects.create(
                    numero=proximo_numero('OS'),
                    pessoa=cliente,
                    equipamento_tipo=request.POST.get('equipamento_tipo') or 'EQUIPAMENTO',
                    marca=(request.POST.get('marca') or '').strip()[:120] or None,
                    modelo=(request.POST.get('modelo') or '').strip()[:120] or None,
                    placa=(request.POST.get('placa') or '').strip().upper()[:10],
                    numero_serie=(request.POST.get('numero_serie') or '').strip()[:120] or None,
                    defeito_relatado=defeito,
                    situacao='ABERTA',
                    usuario_criacao=request.user,
                )
                ordem.registrar_evento('', 'ABERTA', 'OS aberta pelo App Mobile.', request.user)

                for foto in request.FILES.getlist('fotos'):
                    OrdemServicoAnexo.objects.create(
                        ordem_servico=ordem,
                        arquivo=foto,
                        nome=foto.name[:255],
                        tipo=getattr(foto, 'content_type', 'image/jpeg')[:100],
                        usuario=request.user,
                    )
                messages.success(request, f'OS {ordem.numero} aberta com sucesso!')
                return redirect('core:mobile_os_detail', pk=ordem.pk_chave)
        except Exception as exc:
            messages.error(request, f'Erro ao abrir OS: {exc}')

    q = (request.GET.get('q') or '').strip()
    qs = OrdemServico.objects.select_related('pessoa', 'tecnico').order_by('-data_abertura')
    if q:
        qs = qs.filter(
            Q(numero__icontains=q)
            | Q(pessoa__nome__icontains=q)
            | Q(placa__icontains=q)
            | Q(modelo__icontains=q)
        )
    else:
        qs = qs.exclude(situacao__in=['ENTREGUE', 'CANCELADA'])

    clientes = Pessoa.objects.filter(cliente=True, inativo=False).order_by('nome')[:100]
    return render(request, 'mobile/os_list.html', {
        'aba_ativa': 'os',
        'ordens': qs[:50],
        'clientes': clientes,
        'filtro_q': q,
    })


@login_required
def mobile_os_detail_view(request, pk):
    perms = obter_permissoes_usuario(request.user)
    if not perms['pode_os']:
        return _bloquear_sem_permissao(request, 'SERVICOS')

    ordem = get_object_or_404(
        OrdemServico.objects.select_related('pessoa', 'tecnico'),
        pk_chave=pk,
    )
    if request.method == 'POST':
        acao = request.POST.get('acao')
        if acao == 'foto':
            fotos = request.FILES.getlist('fotos')
            for foto in fotos:
                OrdemServicoAnexo.objects.create(
                    ordem_servico=ordem,
                    arquivo=foto,
                    nome=foto.name[:255],
                    tipo=getattr(foto, 'content_type', 'image/jpeg')[:100],
                    usuario=request.user,
                )
            if fotos:
                messages.success(request, f'{len(fotos)} foto(s) anexada(s) à OS {ordem.numero}!')
        elif acao == 'status':
            nova_sit = request.POST.get('situacao') or ordem.situacao
            if nova_sit != ordem.situacao:
                ant = ordem.situacao
                ordem.situacao = nova_sit
                ordem.save(update_fields=['situacao'])
                ordem.registrar_evento(ant, nova_sit, 'Status atualizado pelo App Mobile.', request.user)
                messages.success(request, 'Status atualizado!')
        return redirect('core:mobile_os_detail', pk=ordem.pk_chave)

    portal_url = request.build_absolute_uri(
        reverse('core:portal_os', args=[gerar_token_portal('os', ordem.pk_chave)])
    )
    tel = ''
    if ordem.pessoa:
        raw = ordem.pessoa.celular_principal or ordem.pessoa.telefone_fixo or ''
        tel = ''.join(c for c in raw if c.isdigit())
        if tel and not tel.startswith('55'):
            tel = f'55{tel}'
    msg_wa = 'Olá! Acompanhe sua OS ' + ordem.numero + ' pelo link: ' + portal_url
    wa_url = f'https://wa.me/{tel}?text={quote(msg_wa)}' if tel else f'https://wa.me/?text={quote(msg_wa)}'

    return render(request, 'mobile/os_detail.html', {
        'aba_ativa': 'os',
        'ordem': ordem,
        'itens': ordem.itens.all(),
        'anexos': ordem.anexos.order_by('-data'),
        'situacoes': OrdemServico.SITUACAO_CHOICES,
        'portal_url': portal_url,
        'whatsapp_url': wa_url,
    })


# ===================== FINANCEIRO & DESPESAS MOBILE =====================

@login_required
def mobile_financeiro_view(request):
    perms = obter_permissoes_usuario(request.user)
    if not perms['pode_financeiro']:
        return _bloquear_sem_permissao(request, 'FINANCEIRO')

    hoje = timezone.localdate()
    aba = request.GET.get('aba') or 'receber'

    if request.method == 'POST':
        try:
            descricao = (request.POST.get('descricao') or '').strip()
            valor = _dec(request.POST.get('valor'), '0')
            venc_str = (request.POST.get('data_vencimento') or '').strip()
            ja_pago = request.POST.get('ja_pago') == '1'
            conta_id = request.POST.get('conta_bancaria_id') or None
            fornecedor_id = request.POST.get('pessoa_id') or None

            if not descricao or valor <= 0:
                messages.error(request, 'Informe descrição e valor maior que zero.')
            else:
                try:
                    venc = datetime.strptime(venc_str[:10], '%Y-%m-%d').date() if venc_str else hoje
                except ValueError:
                    venc = hoje

                pessoa = Pessoa.objects.filter(pk=fornecedor_id).first() if fornecedor_id else None
                if not pessoa:
                    emp = Empresa.objects.select_related('pessoa').first()
                    pessoa = emp.pessoa if (emp and emp.pessoa_id) else Pessoa.objects.first()

                situacao = 'PAGO' if ja_pago else 'ABERTO'
                saldo = Decimal('0.00') if ja_pago else valor
                titulo = TituloFinanceiro.objects.create(
                    tipo='P',
                    pessoa=pessoa,
                    numero_documento=descricao[:40],
                    data_emissao=hoje,
                    data_vencimento=venc,
                    data_pagamento=hoje if ja_pago else None,
                    valor_documento=valor,
                    valor_pago=valor if ja_pago else Decimal('0.00'),
                    valor_saldo=saldo,
                    situacao=situacao,
                    usuario_criacao=request.user,
                )
                if ja_pago and conta_id:
                    conta = ContaBancaria.objects.filter(pk=conta_id).first()
                    if conta:
                        from apps.cadastros.models import MovimentacaoBancaria
                        MovimentacaoBancaria.objects.create(
                            conta_bancaria=conta,
                            tipo='D',
                            data_movimento=hoje,
                            valor=valor,
                            descricao=f'Despesa Mobile: {descricao}',
                            titulo_financeiro=titulo,
                            usuario=request.user,
                        )
                        conta.recalcular_saldo()
                messages.success(request, f'Despesa "{descricao}" (R$ {valor:.2f}) registrada!')
                return redirect('/m/financeiro/?aba=pagar')
        except Exception as exc:
            messages.error(request, f'Erro ao lançar despesa: {exc}')

    receber = TituloFinanceiro.objects.filter(
        tipo='R', situacao__in=['ABERTO', 'ATRASADO', 'PARCIAL']
    ).select_related('pessoa').order_by('data_vencimento')[:40]

    pagar = TituloFinanceiro.objects.filter(
        tipo='P', situacao__in=['ABERTO', 'ATRASADO', 'PARCIAL']
    ).select_related('pessoa').order_by('data_vencimento')[:40]

    total_receber = TituloFinanceiro.objects.filter(
        tipo='R', situacao__in=['ABERTO', 'ATRASADO', 'PARCIAL']
    ).aggregate(t=Sum('valor_saldo'))['t'] or Decimal('0')

    total_pagar = TituloFinanceiro.objects.filter(
        tipo='P', situacao__in=['ABERTO', 'ATRASADO', 'PARCIAL']
    ).aggregate(t=Sum('valor_saldo'))['t'] or Decimal('0')

    contas = ContaBancaria.objects.all()
    fornecedores = Pessoa.objects.filter(fornecedor=True, inativo=False).order_by('nome')[:80]

    return render(request, 'mobile/financeiro.html', {
        'aba_ativa': 'financeiro',
        'sub_aba': aba,
        'hoje': hoje,
        'receber': receber,
        'pagar': pagar,
        'total_receber': total_receber,
        'total_pagar': total_pagar,
        'contas': contas,
        'fornecedores': fornecedores,
    })
