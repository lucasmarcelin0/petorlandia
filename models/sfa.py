"""Modelos SQLAlchemy para o módulo SFA — Síndromes Febris Agudas de Orlândia."""
from __future__ import annotations

import enum
import uuid

from extensions import db
from sqlalchemy import Text, UniqueConstraint
from time_utils import utcnow


class SfaPilotParticipant(db.Model):
    """Participante de ensaio, sem vínculo com a coorte municipal/SINAN."""
    __tablename__ = 'sfa_pilot_participant'
    id = db.Column(db.Integer, primary_key=True)
    label = db.Column(db.String(120), nullable=False)
    token = db.Column(db.String(64), nullable=False, unique=True)
    creation_key = db.Column(db.String(64), nullable=False, unique=True)
    reported_onset = db.Column(db.Date)
    context_json = db.Column(db.Text, nullable=False, default='{}')
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    responses = db.relationship('SfaPilotResponse', backref='participant', order_by='SfaPilotResponse.created_at')


class SfaEstagiariaAcesso(db.Model):
    """Papel adicional "Estagiária SFA": abre só a tela Contatos de hoje.

    Não altera ``User.role``. Acesso ativo = ``revogado_em`` vazio.
    """
    __tablename__ = 'sfa_estagiaria_acesso'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    concedido_por = db.Column(db.String(160), nullable=False)
    concedido_em = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)
    revogado_em = db.Column(db.DateTime(timezone=True))
    revogado_por = db.Column(db.String(160))


class SfaPassoPesquisa(db.Model):
    """Passo do roteiro da pesquisa exibido no painel (projeto, TCLE, questionário...)."""
    __tablename__ = 'sfa_passo_pesquisa'
    id = db.Column(db.Integer, primary_key=True)
    ordem = db.Column(db.Integer, nullable=False, default=0)
    titulo = db.Column(db.String(120), nullable=False)
    url = db.Column(db.String(500), nullable=False, default='')
    concluido = db.Column(db.Boolean, nullable=False, default=False)
    concluido_em = db.Column(db.DateTime(timezone=True))
    atualizado_em = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class SfaPilotResponse(db.Model):
    __tablename__ = 'sfa_pilot_response'
    __table_args__ = (UniqueConstraint('pilot_id', 'stage', name='uq_sfa_pilot_response_stage'),)
    id = db.Column(db.Integer, primary_key=True)
    pilot_id = db.Column(db.Integer, db.ForeignKey('sfa_pilot_participant.id'), nullable=False, index=True)
    stage = db.Column(db.String(10), nullable=False)
    interview_date = db.Column(db.Date, nullable=False)
    payload_json = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)


class SfaSimulacaoGrupo(db.Model):
    """Grupo de voluntários que simula o percurso SINAN → T0 → T7 → T30.

    Fica fora da coorte municipal: nada aqui cria SfaPaciente, SINAN ou TCLE.
    """
    __tablename__ = 'sfa_simulacao_grupo'
    id = db.Column(db.Integer, primary_key=True)
    nome = db.Column(db.String(120), nullable=False)
    descricao = db.Column(db.Text, nullable=False, default='')
    token_convite = db.Column(db.String(64), nullable=False, unique=True)
    creation_key = db.Column(db.String(64), nullable=False, unique=True)
    etapas = db.Column(db.String(40), nullable=False, default='sinan,t0,t7,t30')
    agenda = db.Column(db.String(20), nullable=False, default='imediata')
    cenarios_json = db.Column(db.Text, nullable=False, default='{}')
    status = db.Column(db.String(20), nullable=False, default='aberto')
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    participantes = db.relationship('SfaSimulacaoParticipante', backref='grupo',
                                    order_by='SfaSimulacaoParticipante.id',
                                    cascade='all, delete-orphan')


class SfaSimulacaoParticipante(db.Model):
    __tablename__ = 'sfa_simulacao_participante'
    __table_args__ = (UniqueConstraint('grupo_id', 'codigo', name='uq_sfa_simulacao_participante_codigo'),)
    id = db.Column(db.Integer, primary_key=True)
    grupo_id = db.Column(db.Integer, db.ForeignKey('sfa_simulacao_grupo.id'), nullable=False, index=True)
    codigo = db.Column(db.String(12), nullable=False)
    apelido = db.Column(db.String(60), nullable=False, default='')
    perfil = db.Column(db.String(60), nullable=False, default='')
    experiencia_sinan = db.Column(db.String(60), nullable=False, default='')
    token = db.Column(db.String(64), nullable=False, unique=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    respostas = db.relationship('SfaSimulacaoResposta', backref='participante',
                                order_by='SfaSimulacaoResposta.enviado_em',
                                cascade='all, delete-orphan')


class SfaSimulacaoResposta(db.Model):
    __tablename__ = 'sfa_simulacao_resposta'
    __table_args__ = (UniqueConstraint('participante_id', 'etapa', name='uq_sfa_simulacao_resposta_etapa'),)
    id = db.Column(db.Integer, primary_key=True)
    participante_id = db.Column(db.Integer, db.ForeignKey('sfa_simulacao_participante.id'),
                                nullable=False, index=True)
    etapa = db.Column(db.String(10), nullable=False)
    respostas_json = db.Column(db.Text, nullable=False, default='{}')
    avaliacao_json = db.Column(db.Text, nullable=False, default='{}')
    erros_json = db.Column(db.Text, nullable=False, default='[]')
    instrument_version = db.Column(db.String(80), nullable=False, default='')
    iniciado_em = db.Column(db.DateTime(timezone=True))
    enviado_em = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    duracao_segundos = db.Column(db.Integer)


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------

class SfaGrupo(str, enum.Enum):
    A = "A"
    B = "B"
    PENDENTE_REVISAO = "PENDENTE_REVISAO"


class SfaStatusGeral(str, enum.Enum):
    SINAN_NOTIFICADO = "SINAN_Notificado"
    EM_ANDAMENTO = "Em_Andamento"
    COMPLETO = "COMPLETO"
    PERDA_SEGUIMENTO = "PERDA_SEGUIMENTO"


class SfaStatusEtapa(str, enum.Enum):
    AGUARDANDO = "Aguardando"
    COMPLETO = "Completo"
    ATRASADO = "ATRASADO"
    SINAN_AGUARDANDO = "SINAN_Aguardando_T0"
    T0_COMPLETO = "T0_Completo"
    T7_COMPLETO = "T7_Completo"
    T10_COMPLETO = "T10_Completo"
    T30_COMPLETO = "T30_Completo"


class SfaPrioridade(str, enum.Enum):
    ALTA = "Alta"
    MEDIA = "Media"
    BAIXA = "Baixa"


class SfaStatusWhatsapp(str, enum.Enum):
    NAO_ENVIADO = "NAO_ENVIADO"
    ENVIADO = "ENVIADO"
    RESPONDIDO = "RESPONDIDO"
    SEM_WHATSAPP = "SEM_WHATSAPP"
    NAO_SE_APLICA = "NAO_SE_APLICA"


class SfaRetornoContato(str, enum.Enum):
    PENDENTE = "PENDENTE"
    ACEITOU = "ACEITOU"
    RECUSOU = "RECUSOU"
    SEM_RETORNO = "SEM_RETORNO"
    NAO_LOCALIZADO = "NAO_LOCALIZADO"


# ---------------------------------------------------------------------------
# Paciente (registro principal — espelha a aba Cadastro do GAS)
# ---------------------------------------------------------------------------

class SfaPaciente(db.Model):
    __tablename__ = "sfa_paciente"

    id = db.Column(db.Integer, primary_key=True)
    id_estudo = db.Column(db.String(30), unique=True, nullable=False, index=True)
    ficha_sinan = db.Column(db.String(50), index=True)

    # Identificação
    nome = db.Column(db.String(200))
    data_nascimento = db.Column(db.String(20))
    telefone = db.Column(db.String(25))
    bairro = db.Column(db.String(120))
    endereco = db.Column(db.String(300))

    # Classificação
    grupo = db.Column(db.String(30), default=SfaGrupo.PENDENTE_REVISAO.value)

    # Status das etapas
    status_t0 = db.Column(db.String(30), default=SfaStatusEtapa.SINAN_AGUARDANDO.value)
    status_t7 = db.Column(db.String(30))
    status_t10 = db.Column(db.String(30))
    status_t30 = db.Column(db.String(30))
    status_geral = db.Column(db.String(30), default=SfaStatusGeral.SINAN_NOTIFICADO.value)

    # Datas de acompanhamento (armazenadas como string DD/MM/YYYY para compatibilidade)
    data_t0 = db.Column(db.String(15))
    data_t7 = db.Column(db.String(15))
    data_t10 = db.Column(db.String(15))
    data_t30 = db.Column(db.String(15))

    # Operacional (espelha colunas calculadas da planilha)
    fase_atual = db.Column(db.String(60))
    proxima_fase = db.Column(db.String(60))
    proxima_acao = db.Column(db.String(60))
    prioridade_operacional = db.Column(db.String(10))
    dias_para_acao = db.Column(db.Integer)
    data_proxima_acao = db.Column(db.String(15))

    # Contato WhatsApp
    status_whatsapp = db.Column(db.String(30), default=SfaStatusWhatsapp.NAO_ENVIADO.value)
    data_ultimo_whatsapp = db.Column(db.String(15))
    retorno_contato = db.Column(db.String(30), default=SfaRetornoContato.PENDENTE.value)

    # Notas
    observacao_operacional = db.Column(db.Text)

    # Acesso seguro ao Web App (substitui o token do GAS)
    token_acesso = db.Column(db.String(72), unique=True, index=True)

    # Timestamps
    timestamp_cadastro = db.Column(db.DateTime(timezone=True), default=utcnow)
    updated_at = db.Column(db.DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    # Relacionamentos
    resposta_t0 = db.relationship("SfaRespostaT0", backref="paciente", uselist=False,
                                   foreign_keys="SfaRespostaT0.id_estudo",
                                   primaryjoin="SfaPaciente.id_estudo == SfaRespostaT0.id_estudo")
    respostas_t7 = db.relationship("SfaRespostaT7", backref="paciente",
                                   foreign_keys="SfaRespostaT7.id_estudo")
    contexto = db.relationship("SfaContextoEpisodio", backref="paciente", uselist=False)
    contatos = db.relationship("SfaContato", backref="paciente", order_by="SfaContato.ocorrido_em")
    respostas_t10 = db.relationship("SfaRespostaT10", backref="paciente",
                                     foreign_keys="SfaRespostaT10.id_estudo",
                                     primaryjoin="SfaPaciente.id_estudo == SfaRespostaT10.id_estudo")
    respostas_t30 = db.relationship("SfaRespostaT30", backref="paciente",
                                     foreign_keys="SfaRespostaT30.id_estudo",
                                     primaryjoin="SfaPaciente.id_estudo == SfaRespostaT30.id_estudo")

    def gerar_token(self) -> str:
        """Gera e salva um token único de acesso."""
        self.token_acesso = uuid.uuid4().hex + uuid.uuid4().hex[:8]
        return self.token_acesso

    @property
    def primeiro_nome(self) -> str:
        return (self.nome or "Participante").split()[0]

    def __repr__(self) -> str:
        return f"<SfaPaciente {self.id_estudo} {self.nome}>"


# ---------------------------------------------------------------------------
# Respostas dos formulários (espelham as abas T0_raw, T10_raw, T30_raw)
# ---------------------------------------------------------------------------

class SfaRespostaT0(db.Model):
    __tablename__ = "sfa_resposta_t0"

    id = db.Column(db.Integer, primary_key=True)
    id_estudo = db.Column(db.String(30), db.ForeignKey("sfa_paciente.id_estudo"), index=True)
    timestamp = db.Column(db.DateTime(timezone=True), default=utcnow)

    nome = db.Column(db.String(200))
    data_nascimento = db.Column(db.String(20))
    tipo_residencia = db.Column(db.String(60))
    data_inicio_sintomas = db.Column(db.String(15))

    # Impacto socioeconômico
    dias_incap = db.Column(db.Integer, default=0)
    internacao = db.Column(db.String(80))
    custo_total = db.Column(db.Numeric(10, 2), default=0)
    ausencia_familiar = db.Column(db.String(80))

    # JSON completo da resposta
    dados_json = db.Column(db.Text)


class SfaRespostaT10(db.Model):
    __tablename__ = "sfa_resposta_t10"

    id = db.Column(db.Integer, primary_key=True)
    id_estudo = db.Column(db.String(30), db.ForeignKey("sfa_paciente.id_estudo"), index=True)
    timestamp = db.Column(db.DateTime(timezone=True), default=utcnow)

    dias_incap_novos = db.Column(db.Integer, default=0)
    custo_remedios = db.Column(db.Numeric(10, 2), default=0)
    custo_consultas = db.Column(db.Numeric(10, 2), default=0)
    custo_transporte = db.Column(db.Numeric(10, 2), default=0)
    custo_outros = db.Column(db.Numeric(10, 2), default=0)

    dados_json = db.Column(db.Text)

    @property
    def custo_total(self):
        return (
            (self.custo_remedios or 0)
            + (self.custo_consultas or 0)
            + (self.custo_transporte or 0)
            + (self.custo_outros or 0)
        )


class SfaRespostaT7(db.Model):
    __tablename__ = "sfa_resposta_t7"
    __table_args__ = (UniqueConstraint("id_estudo", name="uq_sfa_t7_episodio"),)

    id = db.Column(db.Integer, primary_key=True)
    id_estudo = db.Column(db.String(30), db.ForeignKey("sfa_paciente.id_estudo"), index=True)
    timestamp = db.Column(db.DateTime(timezone=True), default=utcnow)

    dias_incap_novos = db.Column(db.Integer, default=0)
    custo_remedios = db.Column(db.Numeric(10, 2), default=0)
    custo_consultas = db.Column(db.Numeric(10, 2), default=0)
    custo_transporte = db.Column(db.Numeric(10, 2), default=0)
    custo_outros = db.Column(db.Numeric(10, 2), default=0)

    dados_json = db.Column(db.Text)

    @property
    def custo_total(self):
        return (
            (self.custo_remedios or 0)
            + (self.custo_consultas or 0)
            + (self.custo_transporte or 0)
            + (self.custo_outros or 0)
        )


class SfaRespostaT30(db.Model):
    __tablename__ = "sfa_resposta_t30"

    id = db.Column(db.Integer, primary_key=True)
    id_estudo = db.Column(db.String(30), db.ForeignKey("sfa_paciente.id_estudo"), index=True)
    timestamp = db.Column(db.DateTime(timezone=True), default=utcnow)

    dias_incap_novos = db.Column(db.Integer, default=0)
    custo_remedios = db.Column(db.Numeric(10, 2), default=0)
    custo_consultas = db.Column(db.Numeric(10, 2), default=0)
    custo_transporte = db.Column(db.Numeric(10, 2), default=0)
    custo_outros = db.Column(db.Numeric(10, 2), default=0)

    dados_json = db.Column(db.Text)

    @property
    def custo_total(self):
        return (
            (self.custo_remedios or 0)
            + (self.custo_consultas or 0)
            + (self.custo_transporte or 0)
            + (self.custo_outros or 0)
        )


# ---------------------------------------------------------------------------
# Log de importação SINAN (espelha aba SINAN_Importado)
# ---------------------------------------------------------------------------

class SfaSinanLog(db.Model):
    __tablename__ = "sfa_sinan_log"

    id = db.Column(db.Integer, primary_key=True)
    chave_dedup = db.Column(db.String(60), unique=True, nullable=False, index=True)
    ficha_sinan = db.Column(db.String(50))
    n_caso = db.Column(db.String(20))
    nome = db.Column(db.String(200))
    telefone = db.Column(db.String(25))
    bairro = db.Column(db.String(120))
    data_notificacao = db.Column(db.String(20))
    data_inicio_sintomas = db.Column(db.String(20))
    tipo_exame = db.Column(db.String(120))
    resultado = db.Column(db.String(120))
    grupo = db.Column(db.String(20))
    id_estudo_vinculado = db.Column(db.String(30))
    # Variáveis estruturadas para análise e, quando enviada pela rota pré-T0,
    # a ficha operacional completa em `formulario_pre_t0`. A leitura analítica
    # aplica lista de campos autorizados e não exporta esse conteúdo integral.
    dados_json = db.Column(db.Text)
    fonte_complementar = db.Column(db.String(60))
    revisao_status = db.Column(
        db.String(20),
        default="NAO_ESTRUTURADO",
        nullable=False,
        index=True,
    )
    timestamp_importacao = db.Column(db.DateTime(timezone=True), default=utcnow)
    # Agravo e unidade notificante como vieram da origem (planilha ou ficha). Quando a
    # ficha é preenchida na área das unidades, ficam também a unidade cadastrada e a conta autora.
    agravo = db.Column(db.String(40))
    unidade_notificante = db.Column(db.String(180))
    unidade_id = db.Column(db.Integer, db.ForeignKey("sfa_unidade_saude.id"), index=True)
    preenchido_por_id = db.Column(db.Integer, db.ForeignKey("user.id"), index=True)

    unidade = db.relationship("SfaUnidadeSaude", foreign_keys=[unidade_id])
    preenchido_por = db.relationship("User", foreign_keys=[preenchido_por_id])


# ---------------------------------------------------------------------------
# Notificação SINAN pelas unidades de saúde
# ---------------------------------------------------------------------------

class SfaUnidadeSaude(db.Model):
    """Unidade de saúde notificadora, cadastrada pelo administrador."""
    __tablename__ = "sfa_unidade_saude"

    id = db.Column(db.Integer, primary_key=True)
    nome = db.Column(db.String(180), nullable=False)
    cnes = db.Column(db.String(12), index=True)
    telefone = db.Column(db.String(25))
    # Outros nomes pelos quais a unidade aparece na planilha de origem, um por linha.
    apelidos = db.Column(db.Text)
    ativa = db.Column(db.Boolean, nullable=False, default=True)
    criado_por = db.Column(db.String(160), nullable=False)
    criado_em = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)

    responsaveis = db.relationship("SfaUnidadeResponsavel", back_populates="unidade",
                                   order_by="SfaUnidadeResponsavel.concedido_em")

    @property
    def responsaveis_ativos(self) -> list:
        return [vinculo for vinculo in self.responsaveis if vinculo.revogado_em is None]


class SfaUnidadeResponsavel(db.Model):
    """Conta responsável por uma unidade: papel adicional, não altera ``User.role``.

    Uma conta pode responder por mais de uma unidade. Acesso ativo = ``revogado_em`` vazio.
    """
    __tablename__ = "sfa_unidade_responsavel"

    id = db.Column(db.Integer, primary_key=True)
    unidade_id = db.Column(db.Integer, db.ForeignKey("sfa_unidade_saude.id"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    concedido_por = db.Column(db.String(160), nullable=False)
    concedido_em = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)
    revogado_em = db.Column(db.DateTime(timezone=True))
    revogado_por = db.Column(db.String(160))

    unidade = db.relationship("SfaUnidadeSaude", back_populates="responsaveis")
    user = db.relationship("User", foreign_keys=[user_id])


# ---------------------------------------------------------------------------
# Auditoria (espelha aba Auditoria do GAS)
# ---------------------------------------------------------------------------

class SfaAuditoria(db.Model):
    __tablename__ = "sfa_auditoria"

    id = db.Column(db.Integer, primary_key=True)
    timestamp = db.Column(db.DateTime(timezone=True), default=utcnow, index=True)
    nivel = db.Column(db.String(10))    # INFO | WARN | ERROR
    categoria = db.Column(db.String(60))
    funcao = db.Column(db.String(60))
    id_estudo = db.Column(db.String(30))
    mensagem = db.Column(db.Text)
    detalhes_json = db.Column(db.Text)


class SfaInstrumentReview(db.Model):
    __tablename__ = "sfa_instrument_review"

    id = db.Column(db.Integer, primary_key=True)
    kind = db.Column(db.String(20), nullable=False, index=True)
    reviewer_name = db.Column(db.String(160))
    reviewer_email = db.Column(db.String(180))
    reviewer_profile = db.Column(db.String(180))
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, index=True)
    payload_json = db.Column(db.Text)
    ip_address = db.Column(db.String(60))
    user_agent = db.Column(db.Text)


class SfaContextoEpisodio(db.Model):
    """Uma matrícula do estudo representa um episódio; revisões são auditadas."""
    __tablename__ = "sfa_contexto_episodio"
    id_estudo = db.Column(db.String(30), db.ForeignKey("sfa_paciente.id_estudo"), primary_key=True)
    inicio_sintomas = db.Column(db.Date)
    fonte_inicio = db.Column(db.String(200))
    responsavel = db.Column(db.String(160))
    setor = db.Column(db.String(15), index=True)
    malha = db.Column(db.String(30))
    tipo_local = db.Column(db.String(30))
    fonte_local = db.Column(db.String(200))
    local_validado = db.Column(db.Boolean, nullable=False, default=False)
    classificacao = db.Column(db.String(40))
    fonte_classificacao = db.Column(db.String(200))
    atualizado_em = db.Column(db.DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class SfaContato(db.Model):
    __tablename__ = "sfa_contato"
    id = db.Column(db.Integer, primary_key=True)
    id_estudo = db.Column(db.String(30), db.ForeignKey("sfa_paciente.id_estudo"), nullable=False, index=True)
    ocorrido_em = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    etapa = db.Column(db.String(10), nullable=False)
    canal = db.Column(db.String(30), nullable=False)
    resultado = db.Column(db.String(30), nullable=False)
    responsavel = db.Column(db.String(160), nullable=False)
    motivo = db.Column(db.Text)
    proximo_contato = db.Column(db.Date)


class SfaEventoColetivo(db.Model):
    __tablename__ = "sfa_evento_coletivo"
    id = db.Column(db.Integer, primary_key=True)
    titulo = db.Column(db.String(200), nullable=False)
    local = db.Column(db.String(300), nullable=False)
    inicio = db.Column(db.Date, nullable=False)
    fim = db.Column(db.Date)
    exposicao = db.Column(db.Text, nullable=False)
    avaliacao = db.Column(db.String(30), nullable=False, default="PENDENTE")
    avaliador = db.Column(db.String(160))
    justificativa = db.Column(db.Text)
    avaliado_em = db.Column(db.DateTime(timezone=True))
    criado_em = db.Column(db.DateTime(timezone=True), default=utcnow)
    vinculos = db.relationship("SfaEventoVinculo", backref="evento")


class SfaEventoVinculo(db.Model):
    __tablename__ = "sfa_evento_vinculo"
    evento_id = db.Column(db.Integer, db.ForeignKey("sfa_evento_coletivo.id"), primary_key=True)
    id_estudo = db.Column(db.String(30), db.ForeignKey("sfa_paciente.id_estudo"), primary_key=True)
    fonte = db.Column(db.String(200), nullable=False)
    vinculado_em = db.Column(db.DateTime(timezone=True), default=utcnow)


class SfaAcao(db.Model):
    __tablename__ = "sfa_acao"
    id = db.Column(db.Integer, primary_key=True)
    id_estudo = db.Column(db.String(30), db.ForeignKey("sfa_paciente.id_estudo"), index=True)
    evento_id = db.Column(db.Integer, db.ForeignKey("sfa_evento_coletivo.id"), index=True)
    setor = db.Column(db.String(15))
    motivo = db.Column(db.Text, nullable=False)
    tipo = db.Column(db.String(40), nullable=False)
    responsavel = db.Column(db.String(160), nullable=False)
    prazo = db.Column(db.Date, nullable=False)
    status = db.Column(db.String(30), nullable=False, default="ABERTA", index=True)
    criado_em = db.Column(db.DateTime(timezone=True), default=utcnow)
    executado_em = db.Column(db.DateTime(timezone=True))
    verificado_em = db.Column(db.DateTime(timezone=True))
    resultado = db.Column(db.Text)
    evidencia_verificacao = db.Column(db.Text)
    verificador = db.Column(db.String(160))
    horas = db.Column(db.Numeric(8, 2))
    custo = db.Column(db.Numeric(10, 2))
