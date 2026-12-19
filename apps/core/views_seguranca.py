"""
Views de Gestão de Usuários, Perfis de Acesso e Log de Auditoria.
"""

from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from .management.commands.seed_perfis_padrao import PERFIS_PADRAO
from .models import LogAuditoria, PerfilAcesso, UsuarioPerfil


def _dec(val, default='100'):
    try:
        s = str(val if val is not None else default).strip().replace(',', '.')
        return Decimal(s) if s else Decimal(default)
    except (InvalidOperation, ValueError):
        return Decimal(default)


def _garantir_perfis_padrao():
    if not PerfilAcesso.objects.exists():
        for d in PERFIS_PADRAO:
            PerfilAcesso.objects.get_or_create(nome=d['nome'], defaults=d)


@login_required
def seguranca_perfis_view(request):
    _garantir_perfis_padrao()
    perfis = list(PerfilAcesso.objects.all().order_by('nome'))
    usuarios = list(
        User.objects.select_related('perfil_acesso_rel__perfil').order_by('username')
    )
    return render(request, 'core/seguranca_perfis.html', {
        'perfis': perfis,
        'usuarios': usuarios,
    })


@login_required
@require_POST
@transaction.atomic
def perfil_salvar_view(request):
    pk = request.POST.get('pk') or None
    perfil = get_object_or_404(PerfilAcesso, pk=pk) if pk else PerfilAcesso()

    nome = (request.POST.get('nome') or '').strip()
    if not nome:
        messages.error(request, 'Informe o nome do perfil.')
        return redirect('core:seguranca_perfis')

    perfil.nome = nome[:80]
    perfil.descricao = (request.POST.get('descricao') or '').strip()[:255]
    for campo in (
        'pode_comercial', 'pode_os', 'pode_produtos_ver', 'pode_produtos_editar',
        'pode_ver_custo_lucro', 'pode_estoque', 'pode_compras', 'pode_financeiro',
        'pode_fiscal', 'pode_relatorios', 'pode_config_usuarios', 'pode_cancelar_excluir',
    ):
        setattr(perfil, campo, request.POST.get(campo) in ('on', '1', 'true', 'True'))

    perfil.desconto_maximo_percentual = max(
        Decimal('0.00'), min(Decimal('100.00'), _dec(request.POST.get('desconto_maximo_percentual'), '100'))
    )
    perfil.save()
    messages.success(request, f'Perfil "{perfil.nome}" salvo com sucesso!')
    return redirect('core:seguranca_perfis')


@login_required
@require_POST
@transaction.atomic
def usuario_salvar_view(request):
    pk = request.POST.get('pk') or None
    username = (request.POST.get('username') or '').strip()
    email = (request.POST.get('email') or '').strip()
    first_name = (request.POST.get('first_name') or '').strip()
    senha = (request.POST.get('password') or '').strip()
    perfil_id = request.POST.get('perfil_id') or None
    ativo = request.POST.get('ativo') in ('on', '1', 'true', 'True')

    if not username:
        messages.error(request, 'Informe o login (usuário).')
        return redirect('core:seguranca_perfis')

    if pk:
        usr = get_object_or_404(User, pk=pk)
        usr.username = username
        usr.email = email
        usr.first_name = first_name
        usr.is_active = ativo
        if senha:
            usr.set_password(senha)
        usr.save()
    else:
        if User.objects.filter(username=username).exists():
            messages.error(request, f'Já existe um usuário com o login "{username}".')
            return redirect('core:seguranca_perfis')
        if not senha:
            messages.error(request, 'Informe uma senha inicial para o novo usuário.')
            return redirect('core:seguranca_perfis')
        usr = User.objects.create_user(
            username=username, email=email, password=senha, first_name=first_name, is_active=ativo
        )

    if perfil_id:
        perfil = get_object_or_404(PerfilAcesso, pk=perfil_id)
        UsuarioPerfil.objects.update_or_create(
            usuario=usr, defaults={'perfil': perfil, 'ativo': ativo}
        )
    else:
        UsuarioPerfil.objects.filter(usuario=usr).delete()

    messages.success(request, f'Usuário "{usr.username}" salvo com sucesso!')
    return redirect('core:seguranca_perfis')


@login_required
def auditoria_list_view(request):
    q = (request.GET.get('q') or '').strip()
    acao = (request.GET.get('acao') or '').strip()
    modulo = (request.GET.get('modulo') or '').strip()

    qs = LogAuditoria.objects.all()
    if q:
        qs = qs.filter(
            Q(usuario_nome__icontains=q) | Q(descricao__icontains=q) | Q(modelo__icontains=q) | Q(objeto_id__icontains=q)
        )
    if acao:
        qs = qs.filter(acao=acao)
    if modulo:
        qs = qs.filter(modulo__icontains=modulo)

    paginator = Paginator(qs, 40)
    page_obj = paginator.get_page(request.GET.get('page'))

    return render(request, 'core/auditoria_list.html', {
        'logs': page_obj,
        'acoes': LogAuditoria.ACAO_CHOICES,
        'q': q,
        'acao_filtro': acao,
        'modulo_filtro': modulo,
    })
