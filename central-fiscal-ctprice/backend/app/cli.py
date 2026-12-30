"""Comandos administrativos.

python -m app.cli gerar-chave            → imprime uma MASTER_KEY nova (guarde fora do git)
python -m app.cli bootstrap              → cria empresa + administrador inicial (BOOTSTRAP_ADMIN_*)
python -m app.cli demo                   → dados ILUSTRATIVOS no ambiente simulado (sem dados reais)
python -m app.cli ciclo                  → executa um ciclo do worker (diagnóstico)
python -m app.cli verificar-hashes       → confere integridade dos XML assinados
python -m app.cli registrar-xsd M V "F"  → registra hash/versão/fonte dos XSD oficiais
python -m app.cli catalogo               → sincroniza a matriz de capacidades
python -m app.cli saude                  → healthcheck do worker (código de saída)
python -m app.cli painel-notas ARQ.json  → revisão diária do painel de Notas Fiscais (retrato, alertas e cadastro
                                           automático de emissor e tomador; --sem-cadastro só grava o retrato)
python -m app.cli hub-empresas ARQ     → base do HUB (coleção "empresas" do painel): só empresa dela pode ser emissora
python -m app.cli painel-execucao ARQ.json → fila de execuções do painel #9_0 (tela Notas): emite as notas marcadas
                                           e devolve os pedidos que mudaram, para gravar de volta no painel
python -m app.cli teste-prefeitura-cg CNPJ → monta e confere uma DPS de R$ 10 para a HOMOLOGAÇÃO da prefeitura de
                                           Campo Grande (sem valor fiscal); só envia com --enviar
python -m app.cli conferir-guarulhos CNPJ → confere cadastro, certificado e assinatura com a prefeitura de Guarulhos, só com
                                           consulta (não emite); --homologacao --enviar manda um RPS de teste
"""
from __future__ import annotations

import datetime as dt
import sys
from decimal import Decimal

from cryptography.fernet import Fernet
from sqlalchemy import select, text

from .config import get_settings
from .db import session_scope


def gerar_chave():
    print(Fernet.generate_key().decode())


def bootstrap():
    from .models import Membership, Tenant, User
    from .security import hash_password
    s = get_settings()
    if not s.bootstrap_admin_email or not s.bootstrap_admin_password:
        sys.exit("Defina BOOTSTRAP_ADMIN_EMAIL e BOOTSTRAP_ADMIN_PASSWORD no .env")
    with session_scope() as db:
        if db.scalar(select(User).where(User.email == s.bootstrap_admin_email.lower())):
            print("Administrador já existe — nada a fazer.")
            return
        t = Tenant(nome="CT Price Organização Contábil")
        u = User(email=s.bootstrap_admin_email.lower(), nome="Administrador", is_superadmin=True,
                 password_hash=hash_password(s.bootstrap_admin_password))
        db.add_all([t, u])
        db.flush()
        db.add(Membership(tenant_id=t.id, user_id=u.id, role="admin"))
    print("Empresa e administrador criados. Troque a senha no primeiro acesso e ative o MFA.")


def demo():
    """Cadastros fictícios para conhecer o sistema no ambiente SIMULADO."""
    from .models import Customer, Issuer, Membership, RecurrenceRule, ServiceProfile, Tenant, User
    with session_scope() as db:
        u = db.scalar(select(User).where(User.is_superadmin.is_(True)))
        if not u:
            sys.exit("Rode `bootstrap` antes.")
        t = db.get(Tenant, db.scalar(select(Membership.tenant_id).where(Membership.user_id == u.id)))
        if db.scalar(select(Issuer).where(Issuer.tenant_id == t.id, Issuer.cnpj == "11222333000181")):
            print("Dados de demonstração já existem.")
            return
        i = Issuer(tenant_id=t.id, cnpj="11222333000181", razao_social="EMPRESA DEMONSTRAÇÃO LTDA (FICTÍCIA)",
                   inscricao_municipal="000000", municipio_ibge="5002704", uf="MS", op_simples_nacional="3",
                   municipio_nome="CAMPO GRANDE", inscricao_estadual="280000000", crt="3", cep="79002000",
                   logradouro="RUA FICTICIA", numero="100", bairro="CENTRO",
                   reg_ap_trib_sn="1", reg_especial_trib="0", ambiente="simulado", serie_dps="900",
                   email="financeiro@exemplo.com.br", p_tot_trib_sn=Decimal("6.00"))  # % fictício
        db.add(i)
        db.flush()
        sv = ServiceProfile(tenant_id=t.id, issuer_id=i.id, nome="Honorários contábeis (exemplo)",
                            descricao="Serviços de contabilidade - honorários mensais",
                            codigo_trib_nacional="000000", aliquota_iss=Decimal("2.00"), iss_retido=False,
                            retencoes={}, deducoes={}, ibs_cbs={})
        db.add(sv)
        db.flush()
        hoje = dt.date.today()
        for n, (doc, nome, dia, valor, modo) in enumerate([
            ("12345678909", "CLIENTE ILUSTRATIVO UM", 5, "1500.00", "aprovacao"),
            ("11444777000161", "CLIENTE ILUSTRATIVO DOIS LTDA", 10, "2350.75", "automatico"),
            ("98765432100", "CLIENTE ILUSTRATIVO TRÊS", 31, "980.00", "aprovacao"),
        ], start=1):
            c = Customer(tenant_id=t.id, issuer_id=i.id, external_id=f"DEMO-{n:03d}", razao_social=nome,
                         tipo_documento="CPF" if len(doc) == 11 else "CNPJ", documento=doc,
                         email=f"cliente{n}@exemplo.com.br", cep="79002000", logradouro="Rua Exemplo", numero=str(n * 10),
                         bairro="Centro", municipio_ibge="5002704", uf="MS")
            db.add(c)
            db.flush()
            db.add(RecurrenceRule(tenant_id=t.id, issuer_id=i.id, customer_id=c.id, service_profile_id=sv.id,
                                  external_id=f"DEMO-{n:03d}", valor=Decimal(valor), dia=dia, hora=dt.time(8, 0),
                                  data_inicio=hoje.replace(day=1), modo=modo))
        # ---- DF-e (NF-e/NFC-e): produtos, destinatário contribuinte e regras FICTÍCIAS
        import datetime as _dt
        from .fiscal import catalogo
        from .models_fiscal import IssuerEnablement, Product, TaxRule, TaxRuleVersion
        catalogo.sincronizar(db)
        db.add_all([Product(tenant_id=t.id, issuer_id=i.id, codigo="DEMO-01", descricao="PRODUTO DEMONSTRACAO A",
                            ncm="22030000", unidade="UN", origem="0", valor_unitario=Decimal("12.90")),
                    Product(tenant_id=t.id, issuer_id=i.id, codigo="DEMO-02", descricao="PRODUTO DEMONSTRACAO B",
                            ncm="61091000", unidade="UN", origem="0", valor_unitario=Decimal("49.90"))])
        db.add(Customer(tenant_id=t.id, issuer_id=i.id, external_id="DEMO-PJ", razao_social="DESTINATARIO CONTRIBUINTE FICTICIO",
                        tipo_documento="CNPJ", documento="11444777000161", inscricao_estadual="281234567", ind_ie_dest="1",
                        cep="79002000", logradouro="AV FICTICIA", numero="1", bairro="CENTRO", municipio_ibge="5002704",
                        municipio_nome="CAMPO GRANDE", uf="MS", email="destinatario@exemplo.com.br"))
        for modelo in ("55", "65"):
            r = TaxRule(tenant_id=t.id, nome=f"EXEMPLO FICTÍCIO — venda interna {modelo}", modelo=modelo, operacao="venda",
                        cfop="5102", uf_origem="MS")
            db.add(r)
            db.flush()
            db.add(TaxRuleVersion(tenant_id=t.id, rule_id=r.id, versao=1, vigencia_inicio=_dt.date(2026, 1, 1),
                                  parametros={"icms_cst": "00", "icms_aliquota": "17", "pis_cst": "01", "pis_aliquota": "1.65",
                                              "cofins_cst": "01", "cofins_aliquota": "7.6"}, status="aprovada",
                                  fundamento="DADOS FICTÍCIOS PARA DEMONSTRAÇÃO — não usar em emissão real"))
            db.add(IssuerEnablement(tenant_id=t.id, issuer_id=i.id, modelo=modelo, ambiente="simulado", serie="1"))
    print("Demonstração criada (ambiente SIMULADO). Códigos e alíquotas são FICTÍCIOS: ajuste com o responsável fiscal.")


def saude():
    """Healthcheck do worker: falha se nenhum worker deu sinal nos últimos 5 minutos."""
    from sqlalchemy import text
    with session_scope() as db:
        n = db.execute(text("select count(*) from worker_heartbeats where visto_em > now() - interval '5 minutes'")).scalar()
    sys.exit(0 if n else 1)


def verificar_hashes():
    """Confere o SHA-256 de todos os XML de DPS assinados (integridade após restauração)."""
    from .models import FiscalDocument
    from .services import storage
    ok = ruim = 0
    with session_scope() as db:
        for d in db.scalars(select(FiscalDocument)):
            if storage.exists(d.xml_dps_path) and storage.sha256(storage.read(d.xml_dps_path)) == d.xml_dps_sha256:
                ok += 1
            else:
                ruim += 1
                print(f"DIVERGENTE/AUSENTE: {d.id_dps}")
    print(f"{ok} íntegro(s), {ruim} com problema")
    sys.exit(1 if ruim else 0)


def registrar_xsd():
    """Registra (modelo, versão, arquivo, SHA-256, fonte) dos XSD presentes em XSD_DIR.
    Uso: python -m app.cli registrar-xsd <modelo> <versao> "<fonte/URL e data de download>" """
    from pathlib import Path
    from .models_fiscal import SchemaVersion
    from .services.storage import sha256
    if len(sys.argv) < 5:
        sys.exit('Uso: python -m app.cli registrar-xsd <modelo: NFSE|55|65> <versao> "<fonte e data>"')
    modelo, versao, fonte = sys.argv[2], sys.argv[3], sys.argv[4]
    d = Path(get_settings().xsd_dir)
    n = 0
    with session_scope() as db:
        for f in sorted(d.glob("*.xsd")):
            h = sha256(f.read_bytes())
            if not db.scalar(select(SchemaVersion).where(SchemaVersion.arquivo == f.name, SchemaVersion.sha256 == h,
                                                         SchemaVersion.modelo == modelo)):
                db.add(SchemaVersion(modelo=modelo, versao=versao, arquivo=f.name, sha256=h, fonte=fonte,
                                     registrado_por="cli"))
                n += 1
    print(f"{n} arquivo(s) registrado(s) para {modelo} {versao}.")


def sincronizar_catalogo():
    from .fiscal import catalogo
    with session_scope() as db:
        print(f"{catalogo.sincronizar(db)} modelo(s) novo(s) no catálogo.")


def ciclo():
    from .worker import ciclo as c
    print(c())


def painel_notas():
    import json

    from .services import painel_notas as pn
    if len(sys.argv) < 3:
        sys.exit("uso: python -m app.cli painel-notas <arquivo.json> [--verificar | --correcoes | --sem-cadastro]")
    with open(sys.argv[2], encoding="utf-8-sig") as f:  # aceita arquivo com ou sem BOM (Windows)
        conteudo = json.load(f)
    with session_scope() as db:
        if "--correcoes" in sys.argv:  # não grava: o que a revisão diária deve devolver ao painel
            t = pn.contexto_automacao(db).tenant_id
            print(json.dumps({"devolver_ao_painel": pn.correcoes_para_o_painel(db, t)}, ensure_ascii=False))
            return
        if "--verificar" in sys.argv:  # não grava: diz quais empresas novas ler no painel antes da revisão
            faltam = pn.empresas_para_ler(db, pn.contexto_automacao(db).tenant_id, conteudo)
            print(json.dumps({"empresas_para_ler": faltam}, ensure_ascii=False))
            return
        try:
            r = pn.revisao_diaria(db, conteudo, cadastrar="--sem-cadastro" not in sys.argv)
        except pn.RevisaoRecusada as e:
            sys.exit(f"Revisão recusada: {e}")
    print(json.dumps(r, ensure_ascii=False, indent=1, default=str))


def hub_empresas():
    from .services import audit, hub
    from .services import painel_notas as pn
    if len(sys.argv) < 3:
        sys.exit("uso: python -m app.cli hub-empresas <arquivo com a coleção empresas do painel>")
    with open(sys.argv[2], encoding="utf-8-sig") as f:
        texto = f.read()
    with session_scope() as db:
        try:
            ctx = pn.contexto_automacao(db)
            r = hub.carregar(db, ctx.tenant_id, hub.ler(texto))
        except (hub.ListaRecusada, pn.RevisaoRecusada) as e:
            sys.exit(f"Base do HUB recusada: {e}")
        audit.registrar(db, "hub.base_atualizada", tenant_id=ctx.tenant_id, user_id=ctx.user.id, entidade="tenant",
                        entidade_id=ctx.tenant_id, detalhes=r)
    print(r)


def painel_execucao():
    """Fila de execuções do painel #9_0 (config/automacoesExec): emite as notas marcadas pelo analista e devolve,
    em JSON, só os pedidos de notas que mudaram, já no formato do painel (a rotina grava de volta)."""
    import json

    from .services import execucao_painel as ep
    from .services import painel_notas as pn
    if len(sys.argv) < 3:
        sys.exit("uso: python -m app.cli painel-execucao <arquivo.json>  (o documento config/automacoesExec ou a lista)")
    with open(sys.argv[2], encoding="utf-8-sig") as f:
        conteudo = json.load(f)
    fila = conteudo.get("lista") if isinstance(conteudo, dict) else conteudo
    with session_scope() as db:
        try:
            ctx = pn.contexto_automacao(db)
        except pn.RevisaoRecusada as e:
            sys.exit(f"Execução recusada: {e}")
        mudados = ep.acompanhar(db, ctx, fila or [])
    print(json.dumps({"atualizar": mudados}, ensure_ascii=False, default=str))


def teste_prefeitura_cg():
    """Primeiro contato com a prefeitura: uma DPS de homologação (tpAmb 2) com o cadastro e o certificado do emissor.
    Não cria nota, não usa a numeração e não grava nada na Central."""
    import time

    from .models import Customer, Issuer, ServiceProfile
    from .services import emission, prefeitura_cg
    from .services.dps import DpsInvalida, montar_dps, serializar, validar_xsd
    if len(sys.argv) < 3:
        sys.exit("uso: python -m app.cli teste-prefeitura-cg <CNPJ> [--servico cTribNac] [--completar ARQ.json] [--enviar]")
    opc = {a: sys.argv[k + 1] for k, a in enumerate(sys.argv[:-1]) if a in ("--servico", "--completar")}
    with session_scope() as db:
        db.execute(text("set transaction read only"))
        i = db.scalar(select(Issuer).where(Issuer.cnpj == sys.argv[2]))
        if i is None:
            sys.exit("Emissor não encontrado")
        servs = select(ServiceProfile).where(ServiceProfile.issuer_id == i.id, ServiceProfile.ativo.is_(True))
        if "--servico" in opc:
            servs = servs.where(ServiceProfile.codigo_trib_nacional == opc["--servico"])
        serv, cust = db.scalar(servs.limit(1)), db.scalar(select(Customer).where(Customer.issuer_id == i.id).limit(1))
        if serv is None or cust is None:
            sys.exit("O emissor precisa ter um serviço e um tomador cadastrados")
        agora = emission.utcnow().astimezone(emission.tz()).replace(microsecond=0)
        sn = emission.montar_snapshot(i, cust, serv, Decimal("10"), agora.date().replace(day=1), agora.date(),
                                      "TESTE DE HOMOLOGACAO SEM VALOR FISCAL")
        if "--completar" in opc:  # dados que ainda não estão no cadastro: {"issuer": {...}, "service": {...}}
            import json
            with open(opc["--completar"], encoding="utf-8-sig") as f:
                for grupo, campos in json.load(f).items():
                    sn[grupo] |= campos
        try:
            xml, ident = montar_dps(sn, ambiente="homologacao", serie=get_settings().prefeitura_cg_serie,
                                    numero=int(time.time()), dh_emissao=agora, prefeitura=True)
        except DpsInvalida as e:
            sys.exit("Cadastro incompleto:\n- " + "\n- ".join(e.erros))
        mat = emission.material_certificado(db, i, "homologacao")
        xml = emission.assinar(xml, ident, mat, prefeitura=True)
        erros = validar_xsd(xml, assinado=True, ambiente="producao")
        if erros:
            sys.exit("A DPS não passou no XSD:\n- " + "\n- ".join(erros))
        print(f"DPS {ident} pronta e válida no XSD (homologação, R$ 10,00, serviço {serv.codigo_trib_nacional})")
        if "--enviar" not in sys.argv:
            print("Nada foi enviado. Repita com --enviar para mandar à homologação da prefeitura.")
            return
        c = prefeitura_cg.PrefeituraCgHttp("homologacao", mat.cert_pem, mat.key_pem, mat.chain_pem)
        r = c.enviar_dps(serializar(xml))
        print(f"Resposta: {r.tipo} (HTTP {r.http_status}) chave {r.chave_acesso or '-'}")
        for m in r.mensagens:
            print(f"- {m['codigo']}: {m['descricao']}")
        print("Consulta pela DPS:", c.consultar_dps(ident))


def conferir_guarulhos():
    """Confere cadastro, certificado e assinatura com a prefeitura de Guarulhos SEM emitir: monta um RPS de teste, valida
    no XSD e consulta (só leitura) um RPS que não existe. Com --homologacao --enviar, manda o RPS de teste à homologação."""
    import time

    from .models import Customer, Issuer, ServiceProfile
    from .services import emission, guarulhos
    from .services.dps import id_dps, serializar
    if len(sys.argv) < 3:
        sys.exit("uso: python -m app.cli conferir-guarulhos <CNPJ> [--homologacao [--enviar]]")
    amb = "homologacao" if "--homologacao" in sys.argv else "producao"
    with session_scope() as db:
        db.execute(text("set transaction read only"))
        i = db.scalar(select(Issuer).where(Issuer.cnpj == sys.argv[2]))
        serv = i and db.scalar(select(ServiceProfile).where(ServiceProfile.issuer_id == i.id, ServiceProfile.ativo.is_(True)).limit(1))
        cust = i and db.scalar(select(Customer).where(Customer.issuer_id == i.id).limit(1))
        if not (serv and cust):
            sys.exit("Emissor não encontrado, ou sem serviço e tomador cadastrados")
        hoje = emission.utcnow().astimezone(emission.tz()).date()
        # PIS/COFINS do serviço é valor fixo: o teste usa a mesma base, senão a do IBS/CBS fica negativa
        valor = Decimal(str(((serv.retencoes or {}).get("piscofins") or {}).get("vBCPisCofins") or 10))
        sn = emission.montar_snapshot(i, cust, serv, valor, hoje.replace(day=1), hoje, "TESTE DE HOMOLOGACAO SEM VALOR FISCAL")
        falta = guarulhos.pendencias(sn["issuer"], sn["service"])
        if falta:
            sys.exit("Cadastro incompleto:\n- " + "\n- ".join(falta))
        mat = emission.material_certificado(db, i, "producao")
        serie, numero = get_settings().guarulhos_serie, int(time.time())
        xml, ref = guarulhos.montar_rps(sn, serie=serie, numero=numero, emissao=hoje)
        xml = emission.assinar(xml, ref, mat, prefeitura=True)
        erros = guarulhos.validar_xsd(xml)
        if erros:
            sys.exit("O RPS não passou no XSD:\n- " + "\n- ".join(erros))
        print(f"RPS válido no XSD da prefeitura (serviço {serv.codigo_trib_nacional}, código {serv.codigo_servico_prefeitura})")
        c = guarulhos.GuarulhosHttp(amb, mat.cert_pem, mat.key_pem, mat.chain_pem, prestador=sn["issuer"])
        if amb == "homologacao" and "--enviar" in sys.argv:
            r = c.enviar_dps(serializar(xml))
            print(f"Resposta da homologação: {r.tipo}; NFS-e {r.numero_nfse or '-'}")
            for m in r.mensagens:
                print(f"- {m['codigo']}: {m['descricao']}")
        q = c.consultar_dps(id_dps(i.municipio_ibge, "CNPJ", i.cnpj, serie, numero))
        print(f"Consulta em {amb}: {q.situacao} {q.detalhe or ''}".rstrip())
        if q.situacao == "nao_encontrada":
            print("Certificado, inscrição municipal e assinatura aceitos pela prefeitura")


if __name__ == "__main__":
    cmds = {"gerar-chave": gerar_chave, "bootstrap": bootstrap, "demo": demo, "ciclo": ciclo, "saude": saude, "verificar-hashes": verificar_hashes,
            "registrar-xsd": registrar_xsd, "catalogo": sincronizar_catalogo, "painel-notas": painel_notas,
            "hub-empresas": hub_empresas,
            "painel-execucao": painel_execucao, "teste-prefeitura-cg": teste_prefeitura_cg,
            "conferir-guarulhos": conferir_guarulhos}
    if len(sys.argv) < 2 or sys.argv[1] not in cmds:
        sys.exit(__doc__)
    cmds[sys.argv[1]]()
