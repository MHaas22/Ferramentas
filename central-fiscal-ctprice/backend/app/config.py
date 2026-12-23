"""Configuração central. Todos os valores vêm de variáveis de ambiente (.env).

Nenhum segredo possui valor padrão utilizável em produção.
"""
from __future__ import annotations

from typing import Literal

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "CT Price — Central de Documentos Fiscais Eletrônicos"
    app_env: str = Field("desenvolvimento", description="desenvolvimento | homologacao | producao")
    database_url: str = "postgresql+psycopg://postgres@localhost:5432/ctprice"
    timezone: str = "America/Campo_Grande"

    # Chave mestra (Fernet, base64 urlsafe 32 bytes) para criptografar certificado A1 e senha.
    # Em produção deve vir de secret manager / variável injetada, nunca do git.
    master_key: str = ""

    # Sessão / cookies
    session_hours: int = 10
    cookie_secure: bool = True
    cookie_samesite: str = "strict"
    allowed_origins: str = "http://localhost:5173"
    # Endereço público da Central (https://...), usado pelo conector (OAuth + MCP) do painel #9_0
    public_url: str = ""
    # Hosts aceitos como redirect_uri do OAuth do conector (cadastro dinâmico de clientes)
    conector_redirect_hosts: str = "claude.ai,claude.com"

    # Armazenamento privado de XML/PDF
    storage_dir: Path = Path("./storage")

    # ---------------- Controle de ambiente fiscal ----------------
    # simulado: nenhuma chamada de rede. homologacao: produção restrita do Sistema Nacional.
    # producao: bloqueada por padrão; exige as TRÊS travas: esta variável, emissor autorizado
    # e programação autorizada por administrador.
    nfse_homologacao_habilitada: bool = False
    nfse_producao_habilitada: bool = False
    # Convênio do município de incidência "Ativo" no Sistema Nacional: decide as regras de alíquota (E0617, E0625…)
    nfse_convenio_municipal_ativo: bool = True

    # URLs base — CONFIRMAR na documentação oficial vigente antes de habilitar.
    sefin_url_homologacao: str = "https://sefin.producaorestrita.nfse.gov.br/SefinNacional"
    sefin_url_producao: str = "https://sefin.nfse.gov.br/SefinNacional"
    adn_url_homologacao: str = "https://adn.producaorestrita.nfse.gov.br"
    adn_url_producao: str = "https://adn.nfse.gov.br"
    sefin_timeout_s: int = 45
    # Prefeitura de Campo Grande/MS: emissor próprio para quem está fora do Simples (services/prefeitura_cg.py).
    # Desligado, essas empresas continuam indo para a SEFIN Nacional. A chave de produção se soma às travas da NFS-e.
    prefeitura_cg_homologacao_habilitada: bool = False
    prefeitura_cg_producao_habilitada: bool = False
    prefeitura_cg_somente_cnpjs: str = ""  # piloto: só estes CNPJs (separados por vírgula); vazio = todos os não optantes
    prefeitura_cg_url_homologacao: str = "https://nfse2-cgr.dsfweb.com.br/notafiscal-ws"
    prefeitura_cg_url_producao: str = "https://nfseapi.campogrande.ms.gov.br/notafiscal-ws"
    prefeitura_cg_timeout_s: int = 90
    # Série só da Central: 00001 é do emissor web e 10001 já foi usada por outro programa
    prefeitura_cg_serie: str = "20001"
    # Prefeitura de Guarulhos/SP: emissor próprio (GissOnline), services/guarulhos.py. Desligado, nada muda.
    guarulhos_homologacao_habilitada: bool = False
    guarulhos_producao_habilitada: bool = False
    guarulhos_somente_cnpjs: str = ""  # piloto: só estes CNPJs (separados por vírgula); vazio = todas as de Guarulhos
    guarulhos_url_homologacao: str = "https://v2-ws-homologacao.giss.com.br/service-ws/nf/nfse-ws"
    guarulhos_url_producao: str = "https://ws-guarulhos.giss.com.br/service-ws/nf/nfse-ws"
    guarulhos_timeout_s: int = 90
    guarulhos_serie: str = "20001"  # série do RPS só da Central
    guarulhos_xsd_dir: Path | None = None  # vazio = XSD_DIR/referencia/nfse-guarulhos
    # Pasta com os XSD oficiais baixados manualmente do portal gov.br/nfse
    xsd_dir: Path = Path("./xsd")
    xsd_arquivo_dps: str = "DPS_v1.01.xsd"
    # NFS-e: os pacotes de produção (esquemas-xsd-v1.01-20260209) e de produção restrita
    # (esquemas-xsd-producao-restrita-20261124, leiaute NT 009) declaram ambos versao="1.01", mas são
    # incompatíveis entre si. Cada ambiente tem o seu leiaute e a sua pasta de XSD.
    #   nt009 = finNFSe/indDest em infDPS; v101 = finNFSe/indDest/cIndOp dentro do grupo IBSCBS.
    nfse_leiaute_homologacao: Literal["nt009", "v101"] = "nt009"
    nfse_leiaute_producao: Literal["nt009", "v101"] = "v101"
    # Pastas dos XSD por ambiente; vazias = XSD_DIR/nfse-producao-restrita e XSD_DIR/nfse-producao
    # (se a subpasta não existir, usa XSD_DIR, comportamento anterior).
    xsd_dir_nfse_homologacao: Path | None = None
    xsd_dir_nfse_producao: Path | None = None
    xsd_arquivo_nfe: str = "nfe_v4.00.xsd"
    xsd_arquivo_cte: str = "cte_v4.00.xsd"
    xsd_arquivo_cteos: str = "cteOS_v4.00.xsd"
    xsd_arquivo_mdfe: str = "mdfe_v3.00.xsd"

    # Módulos NF-e, NFC-e, CT-e, CT-e OS e MDF-e. Desligado: a Central opera só NFS-e Nacional (decisão de
    # 28/11/2026). O código continua no repositório; a API responde 404 e a interface oculta os menus.
    modulos_dfe_habilitados: bool = False

    # DF-e (NF-e 55 / NFC-e 65) — mesmas travas: homologação e produção desligadas por padrão
    dfe_homologacao_habilitada: bool = False
    dfe_producao_habilitada: bool = False
    dfe_envio_sincrono: bool = True
    # Responsável técnico (grupo infRespTec da NF-e/NFC-e) — obrigatório na SEFAZ-MS (rejeição 972).
    # Sem os quatro campos válidos a transmissão fora do simulador fica bloqueada.
    # PEM com as raízes confiáveis para os web services SEFAZ (certifi + ICP-Brasil v10); vazio = só o certifi
    sefaz_ca_bundle: str = ""
    resp_tec_cnpj: str = ""
    resp_tec_contato: str = ""
    resp_tec_email: str = ""
    resp_tec_fone: str = ""
    ver_aplic: str = "CTPRICE-NFSE-1.0"
    # Algoritmo da assinatura da DPS/eventos NFS-e: "sha256" ou "sha1" (confirmar na produção restrita)
    nfse_assinatura_algoritmo: Literal["sha256", "sha1"] = "sha256"

    # Agendador
    scheduler_interval_s: int = 60
    worker_lease_s: int = 300
    tolerancia_atraso_min: int = 360  # após isso, a emissão é considerada atrasada
    max_tentativas_transitorias: int = 12  # com a espera crescente (até 1 h), cerca de 7 horas fora do ar
    max_consultas_incerto: int = 3
    alerta_certificado_dias: int = 30

    # SMTP
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_starttls: bool = True
    smtp_from: str = "nfse@ctprice.com.br"

    # Upload
    max_upload_mb: int = 5

    # Consulta pública do cartão CNPJ (BrasilAPI, com CNPJá de reserva) para pré-preencher cadastros
    cnpj_consulta_habilitada: bool = True
    cnpj_consulta_timeout_s: int = 10

    # Usuário administrador inicial (somente na primeira execução de `python -m app.cli bootstrap`)
    bootstrap_admin_email: str = ""
    bootstrap_admin_password: str = ""


@lru_cache
def get_settings() -> Settings:
    return Settings()
