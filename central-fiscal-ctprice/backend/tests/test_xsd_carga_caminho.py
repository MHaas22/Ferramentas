"""URL de arquivo que o libxml2 entrega ao resolvedor de XSD -> caminho local (Windows e Linux).

No Windows a URL chega como "file:/C:/..." (uma barra). Antes, o resolvedor só tirava "file://" e não achava o
arquivo; os XSD incluídos eram carregados sem a correção das âncoras e toda série de DPS era recusada.
"""
import os

import pytest

from app.fiscal.xsd_carga import _caminho_local


@pytest.mark.skipif(os.name != "nt", reason="letra de unidade só existe no Windows")
@pytest.mark.parametrize("url", ["file:/C:/x/xsd/tiposSimples_v1.01.xsd",
                                 "file:///C:/x/xsd/tiposSimples_v1.01.xsd"])
def test_url_de_arquivo_no_windows(url):
    assert _caminho_local(url) == r"C:\x\xsd\tiposSimples_v1.01.xsd"


@pytest.mark.skipif(os.name == "nt", reason="caminho POSIX")
def test_url_de_arquivo_no_linux():
    assert _caminho_local("file:///opt/x/xsd/tipos%20simples.xsd") == "/opt/x/xsd/tipos simples.xsd"


def test_caminho_sem_esquema_fica_igual():
    assert _caminho_local("tiposSimples_v1.01.xsd") == "tiposSimples_v1.01.xsd"
