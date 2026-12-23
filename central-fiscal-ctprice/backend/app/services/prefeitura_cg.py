"""Canal da prefeitura de Campo Grande/MS: NFS-e de quem está FORA do Simples Nacional.

Desde 01/10/2026 o município atende o não optante no emissor próprio, com a mesma DPS do padrão nacional (v1.01 com
IBS/CBS); o Emissor Nacional recusa essas empresas com E0039. Contrato: "Guia de Utilização da API", V7 (08/2026),
em https://www.campogrande.ms.gov.br/sefaz/manuais-nota-fiscal/ :
  POST /nfse · GET /nfse/{chave} · GET /nfse/dps/{id} · POST /nfse/{chave}/eventos, com certificado do contribuinte.
A assinatura é RSA-SHA1 com C14N inclusiva (a SEFIN Nacional usa a exclusiva).

O canal nasce desligado (PREFEITURA_CG_PRODUCAO_HABILITADA / PREFEITURA_CG_HOMOLOGACAO_HABILITADA).
"""
from __future__ import annotations

from ..config import get_settings
from .dps import NS, parse_seguro
from .sefin import Consulta, FalhaTransitoria, Resultado, SefinHttp, _sem_xml, gz64, ungz64

CANAL = "prefeitura_cg"
JA_GEROU_NOTA = "E0014"  # mesmo código da SEFIN: o fluxo confere se é esta nota ou outra antes de qualquer reenvio
RECUSA_CERTA = (400, 401, 403, 404, 405, 413, 415, 422)


def _mensagens(body: dict) -> list[dict]:
    """O manual não descreve o corpo do erro: aceita as listas e os nomes de campo usados pelo padrão nacional."""
    campos = {str(k).lower(): v for k, v in body.items()}
    out = []
    for lista in ("erros", "erro", "mensagens", "alertas"):
        itens = campos.get(lista) or []
        for m in itens if isinstance(itens, list) else [itens]:
            if isinstance(m, dict):
                x = {str(k).lower(): v for k, v in m.items()}
                texto = x.get("descricao") or x.get("mensagem") or x.get("message") or str(m)[:300]
                out.append({"codigo": str(x.get("codigo") or x.get("code") or "?"),
                            "descricao": " — ".join(str(t) for t in (texto, x.get("complemento")) if t)[:500]})
            elif m:
                out.append({"codigo": "?", "descricao": str(m)[:500]})
    return out


class PrefeituraCgHttp(SefinHttp):
    def __init__(self, ambiente: str, cert_pem: bytes, key_pem: bytes, chain_pem: bytes = b""):
        super().__init__(ambiente, cert_pem, key_pem, chain_pem)  # a consulta de alíquotas continua no ADN
        s = get_settings()
        self.base = (s.prefeitura_cg_url_producao if ambiente == "producao" else s.prefeitura_cg_url_homologacao).rstrip("/")
        self.timeout = s.prefeitura_cg_timeout_s

    def enviar_dps(self, xml_assinado: bytes) -> Resultado:
        import requests
        ident = parse_seguro(xml_assinado).find(f"{{{NS}}}infDPS").get("Id")
        try:
            r = self._req("POST", f"{self.base}/nfse", json={"dpsXmlGZipB64": gz64(xml_assinado)})
        except requests.ConnectTimeout as e:
            raise FalhaTransitoria(str(e)[:200]) from e
        except (requests.Timeout, requests.ConnectionError) as e:
            return Resultado("incerto", mensagens=[{"codigo": "CONEXAO", "descricao": str(e)[:200]}])
        body = _corpo(r)
        bruto = _sem_xml(body)
        if r.status_code in (200, 201) and _chave(body):
            xml = _xml(body, "nfseXmlGZipB64")
            if xml and _id_dps(xml) != ident:  # resposta de outra nota: nunca grava a chave errada, consulta depois
                return Resultado("incerto", http_status=r.status_code, bruto=bruto, mensagens=[
                    {"codigo": "RESPOSTA", "descricao": "A prefeitura devolveu a NFS-e de outra DPS"}])
            return Resultado("autorizado", chave_acesso=_chave(body), xml_nfse=xml, http_status=r.status_code,
                             bruto=bruto, mensagens=_mensagens(body))
        if r.status_code not in RECUSA_CERTA:
            return Resultado("incerto", http_status=r.status_code, bruto=bruto, mensagens=_mensagens(body))
        msgs = _mensagens(body) or [{"codigo": f"HTTP {r.status_code}",
                                     "descricao": str(body.get("texto") or "Prefeitura recusou sem dizer o motivo")[:500]}]
        if r.status_code == 400 and not any(m["codigo"] == JA_GEROU_NOTA for m in msgs):
            # o código da prefeitura para "DPS já usada" não está no manual: pergunta antes de dar como recusada
            c = self.consultar_dps(ident)
            if c.situacao == "encontrada":
                msgs.insert(0, {"codigo": JA_GEROU_NOTA, "descricao": "Já existe NFS-e gerada com esta série e número de DPS"})
            elif c.situacao == "erro":
                return Resultado("incerto", http_status=r.status_code, bruto=bruto, mensagens=msgs)
        return Resultado("rejeitado", http_status=r.status_code, bruto=bruto, mensagens=msgs)

    def consultar_dps(self, id_dps: str) -> Consulta:
        try:
            r = self._req("GET", f"{self.base}/nfse/dps/{id_dps}")
            if r.status_code == 404:
                # 404 de rota ou de proxy não prova nada: só vale a resposta JSON da própria API
                return (Consulta("nao_encontrada") if "texto" not in _corpo(r)
                        else Consulta("erro", detalhe="HTTP 404 sem resposta da API da prefeitura"))
            if r.status_code != 200:
                return Consulta("erro", detalhe=f"HTTP {r.status_code}")
            chave = _chave(_corpo(r))
            xml = self.obter_nfse(chave) if chave else None
            if not xml:
                return Consulta("erro", detalhe="Prefeitura informou a chave, mas não entregou a NFS-e para conferir")
            if _id_dps(xml) != id_dps:
                return Consulta("erro", detalhe="A prefeitura devolveu a chave de outra DPS")
            return Consulta("encontrada", chave)
        except Exception as e:  # noqa: BLE001
            return Consulta("erro", detalhe=f"{type(e).__name__}: {str(e)[:180]}")

    def registrar_evento(self, chave: str, xml_evento_assinado: bytes) -> Resultado:
        res = super().registrar_evento(chave, xml_evento_assinado)
        if res.tipo == "rejeitado":
            res.mensagens = _mensagens(res.bruto or {}) or res.mensagens
        elif res.tipo == "autorizado":  # o evento gerado pode não ser o cancelamento (pedido em análise)
            try:
                ok = parse_seguro(res.xml_nfse).find(f".//{{{NS}}}e101101") is not None
            except Exception:  # noqa: BLE001
                ok = False
            if not ok:
                return Resultado("incerto", http_status=res.http_status, bruto=res.bruto, mensagens=[
                    {"codigo": "EVENTO", "descricao": "A prefeitura recebeu o pedido, mas não confirmou o cancelamento: "
                                                      "confira a nota no portal"}])
        return res

    def consultar_evento(self, chave: str, codigo: str) -> bytes | None:
        return None  # a API da prefeitura não tem consulta de eventos


def _corpo(r) -> dict:
    try:
        b = r.json()
    except ValueError:
        b = None
    return b if isinstance(b, dict) else {"texto": (r.text or "")[:500]}


def _chave(body: dict) -> str | None:
    """Só os 50 números: a prefeitura devolve a chave com o prefixo do Id ("NFS…"; visto em homologação, 23/12/2026)."""
    return str(body.get("chaveAcesso") or "").strip().removeprefix("NFS") or None


def _xml(body: dict, campo: str) -> bytes | None:
    try:
        return ungz64(body[campo]) if body.get(campo) else None
    except Exception:  # noqa: BLE001 — a nota saiu; só o XML veio ilegível e é buscado depois
        return None


def _id_dps(xml: bytes) -> str | None:
    dps = parse_seguro(xml).find(f".//{{{NS}}}infDPS")
    return dps.get("Id") if dps is not None else None
