"""Confere se este servidor consegue transmitir NFS-e e NF-e (rode depois de instalar ou migrar).

Usa as mesmas funcoes da Central, entao enxerga o que o worker enxerga:
  - XSD oficiais (NFS-e por ambiente; NF-e/NFC-e em XSD_DIR, com hash igual ao registrado no banco);
  - responsavel tecnico (RESP_TEC_*), obrigatorio na SEFAZ-MS;
  - cadeia confiavel dos web services SEFAZ (SEFAZ_CA_BUNDLE), com um teste TLS real na SEFAZ-MS.

Uso (no servidor, PowerShell):
  & C:\\CTPrice\\Ferramentas\\central-fiscal-ctprice\\.venv\\Scripts\\python.exe `
    C:\\CTPrice\\Ferramentas\\central-fiscal-ctprice\\scripts\\migracao\\verificar_transmissao.py
So le e testa: nao altera banco, arquivos nem servicos. Saida 0 = tudo certo; 2 = ha AVISOS.
"""
from __future__ import annotations

import hashlib
import os
import socket
import ssl
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]          # ...\central-fiscal-ctprice
BACKEND = RAIZ / "backend"
SEFAZ_MS = "nfe.sefaz.ms.gov.br"

# mesmo ambiente dos servicos NSSM: .env lido de backend\ e pastas absolutas
os.chdir(BACKEND)
sys.path.insert(0, str(BACKEND))
os.environ.setdefault("XSD_DIR", str(RAIZ / "xsd"))
os.environ.setdefault("STORAGE_DIR", str(RAIZ / "storage"))

avisos: list[str] = []


def ok(t: str) -> None:
    print(f"  OK     {t}")


def aviso(t: str) -> None:
    avisos.append(t)
    print(f"  AVISO  {t}")


def sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main() -> int:
    from app.config import get_settings
    from app.fiscal.dfe import xsd_modelo
    from app.fiscal.nfe_xml import resp_tec
    from app.fiscal.sefaz import _ca_bundle
    from app.services.dps import xsd_disponivel, xsd_path

    s = get_settings()
    nfe = "habilitada" if (s.dfe_producao_habilitada or s.dfe_homologacao_habilitada) else "desligada no .env"
    print(f"Central em {RAIZ}  |  XSD_DIR={s.xsd_dir}  |  NF-e/NFC-e: {nfe}")

    print("NFS-e")
    for amb in ("producao", "homologacao"):
        if xsd_disponivel(amb):
            ok(f"XSD da DPS ({amb}): {xsd_path(amb)}")
        else:
            aviso(f"XSD da DPS ({amb}) ausente: {xsd_path(amb)} (vem do git, em xsd\\nfse-*)")

    print("NF-e / NFC-e")
    p = xsd_modelo("55")
    if p.is_file():
        ok(f"XSD oficial: {p}")
    else:
        aviso(f"XSD oficial ausente: {p}. Sem ele a NF-e fica 'bloqueada'. O pacote de migracao traz os XSD "
              "fora do git (xsd-oficiais); se faltar, baixe o PL vigente no Portal NF-e e confira com o banco.")
    _conferir_hash_xsd(Path(s.xsd_dir))

    rt = resp_tec(s)
    if rt:
        ok(f"responsavel tecnico: CNPJ {rt['CNPJ']} / {rt['xContato']}")
    else:
        aviso("RESP_TEC_CNPJ/CONTATO/EMAIL/FONE incompletos no .env: a NF-e fica 'bloqueada' (obrigatorio na SEFAZ-MS).")

    bundle = _ca_bundle()
    if bundle is True:
        aviso("SEFAZ_CA_BUNDLE vazio: o Python so confia no certifi, que nao tem a raiz ICP-Brasil da SEFAZ-MS "
              "(erro CERTIFICATE_VERIFY_FAILED, nota em 'resultado incerto'). Rode scripts\\migracao\\gerar-cadeia-sefaz.ps1.")
        _testar_tls(None)
    elif not Path(bundle).is_file():
        aviso(f"SEFAZ_CA_BUNDLE aponta para um arquivo que nao existe: {bundle}. Rode gerar-cadeia-sefaz.ps1.")
    else:
        ok(f"SEFAZ_CA_BUNDLE: {bundle}")
        _testar_tls(bundle)

    print()
    if avisos:
        print(f"{len(avisos)} AVISO(S). Resolva antes de ligar o worker ou de emitir NF-e neste servidor.")
        return 2
    print("Tudo certo para transmitir.")
    return 0


def _conferir_hash_xsd(pasta: Path) -> None:
    """Arquivos da versao mais recente registrada (registrar-xsd) de cada modelo DF-e devem bater com o disco."""
    try:
        from sqlalchemy import func, select

        from app.db import SessionLocal
        from app.models_fiscal import SchemaVersion

        with SessionLocal() as db:
            ultimas = db.execute(select(SchemaVersion.modelo, func.max(SchemaVersion.registrado_em))
                                 .where(SchemaVersion.modelo != "NFSE").group_by(SchemaVersion.modelo)).all()
            for modelo, quando in ultimas:
                linhas = db.scalars(select(SchemaVersion).where(SchemaVersion.modelo == modelo,
                                                                SchemaVersion.registrado_em == quando)).all()
                ruins = [r.arquivo for r in linhas if not (pasta / r.arquivo).is_file() or sha256(pasta / r.arquivo) != r.sha256]
                versao = linhas[0].versao if linhas else "?"
                if ruins:
                    aviso(f"modelo {modelo} ({versao}): {len(ruins)} arquivo(s) ausentes ou diferentes do registrado: {', '.join(ruins)}")
                else:
                    ok(f"modelo {modelo} ({versao}): {len(linhas)} arquivo(s) iguais ao registrado no banco")
    except Exception as e:  # banco fora do ar nao impede as outras conferencias
        aviso(f"nao consegui comparar os XSD com o banco ({type(e).__name__}: {str(e)[:120]})")


def _testar_tls(bundle: str | None) -> None:
    """Mesmo criterio do worker (requests usa o bundle, ou o certifi quando SEFAZ_CA_BUNDLE esta vazio)."""
    import certifi

    ctx = ssl.create_default_context(cafile=bundle or certifi.where())
    try:
        with socket.create_connection((SEFAZ_MS, 443), timeout=15) as sock, \
                ctx.wrap_socket(sock, server_hostname=SEFAZ_MS) as tls:
            versao = tls.version()
        ok(f"TLS com {SEFAZ_MS} ({versao}): cadeia do servidor validada")
    except ssl.SSLCertVerificationError as e:
        aviso(f"TLS com {SEFAZ_MS}: certificado NAO validado ({e.verify_message}). Rode gerar-cadeia-sefaz.ps1.")
    except ssl.SSLError as e:
        aviso(f"TLS com {SEFAZ_MS}: falha no handshake ({e.reason or e})")
    except OSError as e:
        aviso(f"TLS com {SEFAZ_MS}: sem conexao para testar ({type(e).__name__}: {str(e)[:100]})")


if __name__ == "__main__":
    sys.exit(main())
