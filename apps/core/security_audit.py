"""
Controle de Permissões por Perfil de Usuário e Registro de Auditoria.
"""

import json
import threading
from decimal import Decimal

from django.contrib import messages
from django.http import JsonResponse
from django.shortcuts import redirect

from .models import LogAuditoria, UsuarioPerfil

_thread_locals = threading.local()


def get_current_user():
    return getattr(_thread_locals, 'user', None)


def get_current_ip():
    return getattr(_thread_locals, 'ip', None)


def _client_ip(request):
    xff = request.META.get('HTTP_X_FORWARDED_FOR')
    if xff:
        return xff.split(',')[0].strip()
    return request.META.get('REMOTE_ADDR')


def registrar_auditoria(
    acao: str,
    modulo: str,
    descricao: str,
    modelo: str = '',
    objeto_id='',
    dados: dict | None = None,
    usuario=None,
    ip: str | None = None,
):
    """Grava uma entrada no LogAuditoria de forma segura (nunca quebra a operação principal)."""
    try:
        usr = usuario if (usuario and getattr(usuario, 'is_authenticated', False)) else get_current_user()
        if usr and not getattr(usr, 'is_authenticated', False):
            usr = None
        usr_nome = usr.username if usr else 'Sistema'
        LogAuditoria.objects.create(
            usuario=usr,
            usuario_nome=usr_nome[:150],
            acao=acao,
            modulo=modulo[:60],
            modelo=modelo[:80],
            objeto_id=str(objeto_id or '')[:60],
            descricao=descricao,
            dados_json=json.dumps(dados, ensure_ascii=False, default=str) if dados else '',
            ip=ip or get_current_ip(),
        )
    except Exception:
        pass


def obter_permissoes_usuario(user) -> dict:
    """
    Retorna as permissões efetivas do usuário.
    Superusers ou usuários sem UsuarioPerfil vinculado mantêm acesso completo por padrão.
    """
    tudo_liberado = {
        'perfil_nome': 'Acesso Total',
        'restrito': False,
        'ativo': True,
        'pode_comercial': True,
        'pode_os': True,
        'pode_produtos_ver': True,
        'pode_produtos_editar': True,
        'pode_ver_custo_lucro': True,
        'pode_estoque': True,
        'pode_compras': True,
        'pode_financeiro': True,
        'pode_fiscal': True,
        'pode_relatorios': True,
        'pode_config_usuarios': True,
        'pode_cancelar_excluir': True,
        'desconto_maximo_percentual': Decimal('100.00'),
    }
    if not user or not getattr(user, 'is_authenticated', False):
        return {**tudo_liberado, 'ativo': False}
    if user.is_superuser:
        return {**tudo_liberado, 'perfil_nome': 'Superusuário'}

    try:
        up = UsuarioPerfil.objects.select_related('perfil').filter(usuario=user).first()
    except Exception:
        return tudo_liberado

    if not up:
        return tudo_liberado

    if not up.ativo:
        return {
            'perfil_nome': f'{up.perfil.nome} (Bloqueado)',
            'restrito': True,
            'ativo': False,
            'pode_comercial': False,
            'pode_os': False,
            'pode_produtos_ver': False,
            'pode_produtos_editar': False,
            'pode_ver_custo_lucro': False,
            'pode_estoque': False,
            'pode_compras': False,
            'pode_financeiro': False,
            'pode_fiscal': False,
            'pode_relatorios': False,
            'pode_config_usuarios': False,
            'pode_cancelar_excluir': False,
            'desconto_maximo_percentual': Decimal('0.00'),
        }

    p = up.perfil
    return {
        'perfil_nome': p.nome,
        'restrito': True,
        'ativo': True,
        'pode_comercial': p.pode_comercial,
        'pode_os': p.pode_os,
        'pode_produtos_ver': p.pode_produtos_ver,
        'pode_produtos_editar': p.pode_produtos_editar,
        'pode_ver_custo_lucro': p.pode_ver_custo_lucro,
        'pode_estoque': p.pode_estoque,
        'pode_compras': p.pode_compras,
        'pode_financeiro': p.pode_financeiro,
        'pode_fiscal': p.pode_fiscal,
        'pode_relatorios': p.pode_relatorios,
        'pode_config_usuarios': p.pode_config_usuarios,
        'pode_cancelar_excluir': p.pode_cancelar_excluir,
        'desconto_maximo_percentual': Decimal(str(p.desconto_maximo_percentual or 100)),
    }


def validar_desconto_usuario(user, valor_bruto, valor_desconto):
    """Valida se o desconto aplicado respeita o limite do perfil do usuário."""
    perms = obter_permissoes_usuario(user)
    bruto = Decimal(str(valor_bruto or 0))
    desc = Decimal(str(valor_desconto or 0))
    if bruto <= 0 or desc <= 0:
        return True, ''
    perc = (desc / bruto * Decimal('100')).quantize(Decimal('0.01'))
    limite = perms['desconto_maximo_percentual']
    if perc > limite:
        return False, f'Desconto de {perc:.2f}% excede o limite do seu perfil ({perms["perfil_nome"]}: máx. {limite:.2f}%).'
    return True, ''


class PerfilEAuditoriaMiddleware:
    """
    1. Injeta usuário e IP no thread-local para auditoria automática nos signals.
    2. Verifica permissões do PerfilAcesso antes de executar a view.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        _thread_locals.user = getattr(request, 'user', None)
        _thread_locals.ip = _client_ip(request)
        try:
            bloqueio = self._verificar_acesso(request)
            if bloqueio is not None:
                return bloqueio
            return self.get_response(request)
        finally:
            _thread_locals.user = None
            _thread_locals.ip = None

    def _negar(self, request, motivo: str, perms: dict):
        registrar_auditoria(
            acao='ACESSO_NEGADO',
            modulo='Segurança',
            descricao=f'{motivo} | Rota: {request.path}',
            usuario=request.user,
            ip=_client_ip(request),
        )
        is_ajax = (
            request.headers.get('X-Requested-With') == 'XMLHttpRequest'
            or 'application/json' in (request.headers.get('Accept') or '')
            or request.path.startswith('/servicos/api/')
            or '/api/' in request.path
        )
        if is_ajax:
            return JsonResponse({'sucesso': False, 'erro': motivo}, status=403)
        messages.error(request, f'Acesso negado ({perms["perfil_nome"]}): {motivo}')
        return redirect('core:home')

    def _verificar_acesso(self, request):
        user = getattr(request, 'user', None)
        if not user or not user.is_authenticated or user.is_superuser:
            return None

        path = request.path or '/'
        if (
            path == '/'
            or path.startswith('/static/')
            or path.startswith('/media/')
            or path.startswith('/accounts/')
            or path.startswith('/admin/')
        ):
            return None

        perms = obter_permissoes_usuario(user)
        if not perms['restrito']:
            return None
        if not perms['ativo']:
            return self._negar(request, 'Seu perfil de acesso está inativo.', perms)

        # Regras de cancelamento/exclusão
        if any(seg in path for seg in ('/excluir/', '/deletar/', '/cancelar/', '/estornar/')):
            if not perms['pode_cancelar_excluir']:
                return self._negar(request, 'Seu perfil não tem permissão para cancelar, estornar ou excluir registros.', perms)

        # Regras por módulo
        regras = [
            ('/seguranca/', 'pode_config_usuarios', 'Gerenciar Usuários, Perfis e Auditoria'),
            ('/cadastros/empresa/', 'pode_config_usuarios', 'Configurações da Empresa'),
            ('/cadastros/financeiro/', 'pode_financeiro', 'Módulo Financeiro'),
            ('/cadastros/caixa/', 'pode_financeiro', 'Controle de Caixa'),
            ('/cadastros/entradas/', 'pode_compras', 'Compras / Entrada de XML'),
            ('/estoque/', 'pode_estoque', 'Módulo de Estoque'),
            ('/relatorios/', 'pode_relatorios', 'Relatórios Gerenciais'),
            ('/servicos/os/', 'pode_os', 'Ordens de Serviço'),
            ('/servicos/orcamentos/', 'pode_comercial', 'Orçamentos'),
            ('/servicos/pedidos/', 'pode_comercial', 'Pedidos de Venda'),
            ('/cadastros/pdv/', 'pode_comercial', 'PDV'),
            ('/cadastros/vendas/', 'pode_comercial', 'Vendas'),
            ('/cadastros/condicionais/', 'pode_comercial', 'Condicionais'),
            ('/fiscal/', 'pode_fiscal', 'Módulo Fiscal'),
        ]
        for prefixo, chave_perm, nome_mod in regras:
            if path.startswith(prefixo) and not perms.get(chave_perm, False):
                return self._negar(request, f'Sem permissão para acessar {nome_mod}.', perms)

        if path.startswith('/cadastros/produtos/') or path.startswith('/cadastros/pessoas/'):
            if not perms['pode_produtos_ver']:
                return self._negar(request, 'Sem permissão para visualizar Produtos/Clientes.', perms)
            if any(seg in path for seg in ('/novo/', '/editar/', '/criar/')) and not perms['pode_produtos_editar']:
                return self._negar(request, 'Sem permissão para cadastrar ou editar Produtos/Clientes.', perms)

        return None
