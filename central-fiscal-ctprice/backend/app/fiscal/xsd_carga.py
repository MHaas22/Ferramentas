"""Carga de XSD oficiais com correção de padrões ancorados.

O pacote de produção da NFS-e Nacional (esquemas-xsd-v1.01-20260209) traz ao menos um padrão escrito no
estilo de regex comum, com âncoras: TSSerieDPS = "^0{0,4}\\d{1,5}$". Na linguagem de expressões do XML Schema
o casamento já é implícito na string inteira e "^"/"$" são caracteres literais, então o lxml/libxml2 recusa
qualquer série. A SEFIN (que lê as âncoras como âncoras) aceita. O pacote de produção restrita de 24/11/2026
corrigiu o mesmo tipo para "[0-9]{1,4}|[0-8][0-9]{4}".

Ao carregar, removemos somente o par "^…$" das extremidades de um xs:pattern — nada mais é alterado — e
devolvemos a lista do que foi ajustado, para registro em log e auditoria. O arquivo em disco não é modificado.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path
from urllib.parse import unquote, urlparse
from urllib.request import url2pathname

from lxml import etree

log = logging.getLogger(__name__)
XS = "{http://www.w3.org/2001/XMLSchema}"


def _normalizar(doc: etree._ElementTree, nome: str, ajustes: list[str]) -> None:
    for p in doc.getroot().iter(f"{XS}pattern"):
        v = p.get("value") or ""
        if len(v) >= 2 and v.startswith("^") and v.endswith("$") and not v.endswith("\\$"):
            novo = v[1:-1]
            tipo = next((a.get("name") for a in p.iterancestors() if a.get("name")), "?")
            p.set("value", novo)
            ajustes.append(f"{nome}: {tipo} pattern {v!r} -> {novo!r}")


_SIMPLES = etree.XMLParser(resolve_entities=False, no_network=True)


def _caminho_local(url: str) -> str:
    """URL de arquivo do libxml2 -> caminho do sistema. No Windows ela chega como "file:/C:/..." (uma barra)
    ou "file:///C:/..."; no Linux como "file:///opt/..." ou caminho puro."""
    if url.startswith("file:"):
        return url2pathname(unquote(urlparse(url).path))
    return url


class _Resolver(etree.Resolver):
    def __init__(self, ajustes: list[str]):
        super().__init__()
        self.ajustes = ajustes

    def resolve(self, url, pubid, context):
        caminho = _caminho_local(url)
        if not (caminho.endswith(".xsd") and os.path.isfile(caminho)):
            return None
        with open(caminho, "rb") as f:  # parser simples: o próprio resolvedor não pode ser chamado de novo aqui
            doc = etree.ElementTree(etree.fromstring(f.read(), _SIMPLES, base_url=caminho))
        _normalizar(doc, os.path.basename(caminho), self.ajustes)
        return self.resolve_string(etree.tostring(doc), context, base_url=url)


def _parser(ajustes: list[str]) -> etree.XMLParser:
    p = etree.XMLParser(resolve_entities=False, no_network=True)
    p.resolvers.add(_Resolver(ajustes))
    return p


def carregar_schema(caminho: str | Path) -> tuple[etree.XMLSchema, list[str]]:
    """Compila o XSD (e os incluídos) corrigindo padrões ancorados. Retorna (schema, ajustes)."""
    ajustes: list[str] = []
    caminho = str(Path(caminho).resolve())
    with open(caminho, "rb") as f:
        doc = etree.ElementTree(etree.fromstring(f.read(), _parser(ajustes), base_url=caminho))
    _normalizar(doc, os.path.basename(caminho), ajustes)
    sch = etree.XMLSchema(doc)
    for a in ajustes:
        log.warning("XSD ajustado ao carregar (âncora ^…$ removida): %s", a)
    return sch, ajustes
