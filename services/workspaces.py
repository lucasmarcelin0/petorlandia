"""Request-scoped navigation derived from the same helpers used by routes."""
from dataclasses import dataclass, replace

from flask import g, url_for
from flask_login import current_user


@dataclass(frozen=True)
class WorkAction:
    label: str
    url: str
    icon: str


@dataclass(frozen=True)
class Workspace:
    key: str
    label: str
    icon: str
    actions: tuple[WorkAction, ...]


@dataclass(frozen=True)
class Experience:
    workspaces: tuple[Workspace, ...] = ()
    capabilities: frozenset[str] = frozenset()

    @property
    def primary_workspace(self):
        return self.workspaces[0] if self.workspaces else None

    @property
    def visible_nav(self):
        return self.workspaces


def resolve_experience(user, *, active_vet=False, accounting=False, store=None, clinic_access=False, dengue=False,
                       sinan=False, loja_operada=None, limpeza=frozenset(), limpeza_aberta=False,
                       academy=False, sfa_estagiaria=False):
    from helpers import active_internship_staff, can_start_consulta, user_has_role, user_has_worker

    if not getattr(user, 'is_authenticated', False):
        return Experience()
    role = (getattr(user, 'role', None) or '').lower()
    admin = role == 'admin'
    internship = active_internship_staff(user)
    capabilities = set()
    areas = []

    def action(label, endpoint, icon, **values):
        return WorkAction(label, url_for(endpoint, **values), icon)

    def area(key, label, icon, *actions):
        areas.append(Workspace(key, label, icon, actions))
        capabilities.add(key)

    if admin:
        area('admin', 'Administração', 'fa-chart-line',
             action('Painel de operação', 'painel_admin.index', 'fa-gauge'),
             action('Alertas', 'admin_notifications', 'fa-bell'),
             action('Funil do produto', 'admin_routes.product_analytics_dashboard', 'fa-chart-line'))
    if active_vet or user_has_worker(user, 'colaborador') or admin or (internship and internship.can_view_full_calendar):
        area('professional', 'Área profissional', 'fa-stethoscope',
             action('Agenda', 'appointments', 'fa-calendar-check'),
             action('Animais', 'novo_animal', 'fa-paw'),
             action('Tutores', 'tutores', 'fa-users'),
             action('Minha clínica', 'minha_clinica', 'fa-hospital'))
    elif getattr(user, 'clinicas', None) or (clinic_access and user_has_worker(user, 'staff', 'assistente')):
        area('clinic', 'Minha clínica', 'fa-hospital',
             action('Gerenciar clínica', 'minha_clinica', 'fa-hospital'))
    elif getattr(user, 'veterinario', None):
        area('membership', 'Acesso profissional', 'fa-id-card',
             action('Revisar assinatura', 'veterinarian_membership', 'fa-id-card'))
    # Contabilidade logo depois da área profissional, antes de loja e entregas.
    if accounting:
        area('accounting', 'Contabilidade', 'fa-chart-line',
             action('Painel do mês', 'contabilidade_home', 'fa-scale-balanced'),
             action('Contas e despesas', 'contabilidade_contas', 'fa-file-invoice-dollar'),
             action('Financeiro', 'contabilidade_financeiro', 'fa-chart-line'),
             WorkAction('Pagamentos', '/contabilidade/pagamentos', 'fa-wallet'),
             WorkAction('Obrigações', '/contabilidade/obrigacoes', 'fa-file-invoice'),
             WorkAction('NFS-e', '/contabilidade/nfse', 'fa-receipt'))
    if store:
        area('store', store.nome, 'fa-store',
             action('Minha loja', 'casa_de_racao_dashboard', 'fa-store', casa_id=store.id),
             action('Produtos', 'casa_de_racao_produtos', 'fa-box-open', casa_id=store.id),
             action('Vendas', 'casa_de_racao_vendas', 'fa-chart-line', casa_id=store.id),
             action('Entregas', 'casa_de_racao_entregas', 'fa-truck', casa_id=store.id))
    if loja_operada and not (store and store.id == loja_operada.id):
        # Operador da loja (equipe): o dia a dia, sem o painel do dono.
        acoes_loja = [
            action('Caixa', 'loja_caixa', 'fa-cash-register', casa_id=loja_operada.id),
            action('Vendas online', 'casa_de_racao_vendas', 'fa-chart-line', casa_id=loja_operada.id),
        ]
        if getattr(loja_operada, 'entregas_proprias', False):
            acoes_loja.append(action('Entregas', 'casa_de_racao_entregas', 'fa-truck', casa_id=loja_operada.id))
        acoes_loja += [
            action('Banho e tosa', 'loja_banho_tosa_agenda', 'fa-scissors', casa_id=loja_operada.id),
            action('Estoque', 'loja_estoque', 'fa-boxes-stacked', casa_id=loja_operada.id),
            action('Produtos', 'casa_de_racao_produtos', 'fa-box-open', casa_id=loja_operada.id),
        ]
        area('store_operator', loja_operada.nome, 'fa-cash-register', *acoes_loja)
    if user_has_worker(user, 'delivery') or admin:
        area('delivery', 'Área de Entregas', 'fa-truck',
             action('Solicitações', 'list_delivery_requests', 'fa-truck'))
    if user_has_role(user, 'parceiro', 'admin'):
        area('partner', 'Área do Parceiro', 'fa-handshake',
             action('Painel do parceiro', 'parceiro_dashboard', 'fa-handshake'),
             action('Cadastrar estabelecimento', 'parceiro_novo_estabelecimento', 'fa-plus'))
    if user_has_role(user, 'vacinador', 'admin'):
        area('vaccinator', 'Área do Vacinador', 'fa-syringe',
             action('Vacinação', 'vacina_pmo', 'fa-syringe'))
    if dengue or admin:
        # Papel adicional "Combate à dengue" (services.entomologia_acesso): não depende de role.
        area('dengue', 'Combate à dengue', 'fa-mosquito',
             action('Painel do território', 'sfa_routes.entomologia', 'fa-map-location-dot'),
             action('Casa a casa', 'sfa_routes.casa_a_casa', 'fa-house-circle-check'),
             action('Atualizar dados', 'sfa_routes.entomologia_atualizar', 'fa-upload'),
             action('Página pública', 'vigilancia_publica.painel_aedes_publico', 'fa-bullhorn'))
    if sinan or admin:
        # Responsáveis por unidade de saúde (services.sfa_notificacao): papel adicional, como o da dengue.
        acoes = [action('Nova ficha', 'sfa_routes.notificacao_nova', 'fa-file-circle-plus'),
                 action('Fichas da unidade', 'sfa_routes.notificacao_fichas', 'fa-folder-open'),
                 action('Panorama das unidades', 'sfa_routes.notificacao_panorama', 'fa-chart-column')]
        if admin:
            acoes.append(action('Unidades e responsáveis', 'sfa_routes.notificacao_unidades', 'fa-hospital-user'))
        area('sinan', 'Notificação SINAN', 'fa-file-medical', *acoes)
    if sfa_estagiaria:
        # Papel adicional "Estagiária SFA" (services.sfa_estagiaria_acesso): só a lista do dia.
        area('sfa_estagiaria', 'Pesquisa SFA', 'fa-comments',
             action('Contatos de hoje', 'sfa_routes.area_do_dia', 'fa-comments'))
    if limpeza or limpeza_aberta:
        area('limpeza', 'Prefeitura integrada', 'fa-building-columns',
             action('Acessar Prefeitura integrada', 'limpeza_urbana.inicio', 'fa-building-columns'))
    if academy:
        # Marcelino Academy (services.academy): administrador, professores e alunos matriculados.
        area('academy', 'Marcelino Academy', 'fa-language',
             action('Meus cursos de inglês', 'academy.inicio', 'fa-book-open'))
    if internship:
        area('internship', 'Estágio supervisionado', 'fa-user-graduate',
             action('Minha clínica de estágio', 'student_internship_clinic', 'fa-hospital',
                    clinica_id=internship.clinic_id))
    if user_has_worker(user, 'estudante') or user_has_role(user, 'estagiario'):
        area('student', 'Estudar', 'fa-graduation-cap',
             action('Biblioteca educacional', 'student_hub', 'fa-book'),
             action('Prática simulada', 'student_practice', 'fa-graduation-cap'))
    if active_vet:
        capabilities.add('documents')
    if can_start_consulta(user):
        capabilities.add('start_consultation')
    from services.internacao_access import pode_acessar_internacao
    if pode_acessar_internacao(user):
        hospital_action = action('Internação', 'internacao.painel', 'fa-bed-pulse')
        capabilities.add('hospitalization')
        for index, workspace in enumerate(areas):
            if workspace.key in {'professional', 'clinic'}:
                areas[index] = replace(workspace, actions=(*workspace.actions, hospital_action))
                break
        else:
            area('hospitalization', 'Internação', 'fa-bed-pulse', hospital_action)
    return Experience(tuple(areas), frozenset(capabilities))


def current_experience():
    if 'user_experience' not in g:
        from context_processors import inject_has_clinic_access, inject_minha_casa_de_racao, loja_operada_do_usuario
        from helpers import _user_can_access_accounting, is_veterinarian
        from services.entomologia_acesso import membro_equipe
        from services.academy import tem_acesso as academy_tem_acesso
        from services.limpeza_urbana import comunicacao_aberta, papeis_de
        from services.sfa_notificacao import pode_acessar as pode_acessar_sinan
        from services.sfa_estagiaria_acesso import eh_estagiaria

        g.user_experience = resolve_experience(
            current_user,
            active_vet=is_veterinarian(current_user),
            accounting=_user_can_access_accounting(current_user),
            store=inject_minha_casa_de_racao()['minha_casa_de_racao'],
            clinic_access=inject_has_clinic_access()['has_clinic_access'],
            dengue=membro_equipe(current_user),
            sinan=pode_acessar_sinan(current_user),
            loja_operada=loja_operada_do_usuario(),
            limpeza=papeis_de(current_user),
            limpeza_aberta=_limpeza_aberta(comunicacao_aberta),
            academy=academy_tem_acesso(current_user),
            sfa_estagiaria=eh_estagiaria(current_user),
        )
    return g.user_experience


def _limpeza_aberta(consulta):
    try:
        return consulta()
    except Exception:
        return False


def home_next_actions(user, experience, pets, overdue, appointments):
    """Only query operational data for the workspaces visible to this user."""
    from models import CasaDeRacao, DeliveryRequest, Order, Payment, PaymentStatus, Product, StorePaymentAccount
    from helpers import user_has_role, user_has_worker

    actions = []

    def add(label, detail, endpoint, icon, tone='normal', **values):
        actions.append(dict(label=label, detail=detail, url=url_for(endpoint, **values),
                            icon=icon, tone=tone))

    if 'store' in experience.capabilities:
        store = CasaDeRacao.query.filter_by(owner_id=user.id).first()
        if store:
            if not Product.query.filter_by(casa_de_racao_id=store.id).first():
                add('Preparar catálogo', 'Cadastre o primeiro produto com preço e estoque.',
                    'casa_de_racao_produtos', 'fa-box-open', casa_id=store.id)
            elif Product.query.filter_by(casa_de_racao_id=store.id, status='pending').first() and store.status == 'ativa':
                add('Publicar produtos preparados', 'Sua loja foi aprovada. Revise e ative os produtos.',
                    'casa_de_racao_produtos', 'fa-box-open', casa_id=store.id)
            payment = StorePaymentAccount.query.filter_by(casa_de_racao_id=store.id, provider='mercado_pago').first()
            if not payment or payment.status != 'connected':
                add('Configurar recebimentos', 'Conecte sua conta Mercado Pago.',
                    'casa_de_racao_dashboard', 'fa-wallet', casa_id=store.id, _anchor='recebimentos')
            if store.status != 'ativa':
                add('Acompanhar ativação da loja',
                    'Cadastro em análise.' if store.status == 'pendente' else 'Loja suspensa. Consulte a situação do cadastro.',
                    'casa_de_racao_dashboard', 'fa-store', casa_id=store.id)
    if 'delivery' in experience.capabilities and user_has_worker(user, 'delivery'):
        delivery = (DeliveryRequest.query.filter_by(worker_id=user.id, status='em_andamento', archived=False)
                    .order_by(DeliveryRequest.accepted_at, DeliveryRequest.id).first())
        if delivery:
            add('Continuar entrega', 'Uma entrega aceita aguarda conclusão.',
                'delivery_detail', 'fa-truck', req_id=delivery.id)
        else:
            add('Ver solicitações de entrega', 'Consulte as entregas disponíveis.',
                'list_delivery_requests', 'fa-truck')
    if 'professional' in experience.capabilities:
        add('Atendimentos e retornos', 'Agenda, solicitações e próximos pacientes.',
            'appointments', 'fa-calendar-check')
        if getattr(user, 'veterinario', None):
            from helpers import ensure_veterinarian_membership
            membership = ensure_veterinarian_membership(user.veterinario)
            if membership and not membership.has_payment_method():
                add('Revisar meu plano profissional', 'Confira a avaliação gratuita e as condições de continuidade.',
                    'veterinarian_membership', 'fa-id-card')
    if 'accounting' in experience.capabilities:
        add('Fechar o mês da clínica', 'Resultado, contas a pagar e envio ao contador.',
            'contabilidade_home', 'fa-scale-balanced')
    if 'partner' in experience.capabilities and user_has_role(user, 'parceiro'):
        add('Ativar estabelecimentos', 'Acompanhe os cadastros e as pendências das lojas.',
            'parceiro_dashboard', 'fa-handshake')
    for pet in pets:
        if overdue.get(pet.id):
            add(f'Revisar vacinas de {pet.name}', f'{len(overdue[pet.id])} dose(s) com data vencida no cadastro.',
                'ficha_animal', 'fa-syringe', tone='attention', animal_id=pet.id)
    for pet in pets:
        if pet.id in appointments:
            add(f'Próximo atendimento de {pet.name}', 'Confira o agendamento e os detalhes do atendimento.',
                'minhas_solicitacoes', 'fa-calendar-check')
    if not pets and not experience.workspaces:
        add('Cadastrar meu primeiro pet', 'Comece a organizar vacinas e atendimentos.',
            'add_animal', 'fa-paw')
    if not experience.workspaces:
        if (Order.query.join(Order.payment).filter(Order.user_id == user.id, Payment.status == PaymentStatus.COMPLETED).first()):
            add('Comprar novamente', 'Reveja seus produtos e as opções de assinatura disponíveis.',
                'minhas_compras', 'fa-arrows-rotate')
    # Clinical reminders stay visible even when a user also owns a business.
    actions.sort(key=lambda item: item['tone'] != 'attention')
    return actions
