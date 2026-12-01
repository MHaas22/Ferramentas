"""CPF/CNPJ como texto, CNPJ alfanumérico e valores decimais."""
from decimal import Decimal

import pytest

from app.security import cnpj_valido, cpf_valido, limpar_documento, tipo_documento
from app.services.importer import parse_valor


def _cpf_com_dv(base9: str) -> str:
    d = [int(c) for c in base9]
    for n in (9, 10):
        s = sum(d[i] * ((n + 1) - i) for i in range(n))
        d.append((s * 10) % 11 % 10)
    return "".join(map(str, d))


def test_cpf_com_zeros_a_esquerda_preservado_como_texto():
    cpf = _cpf_com_dv("001234567")
    assert cpf.startswith("00") and cpf_valido(cpf)
    assert limpar_documento(f"{cpf[:3]}.{cpf[3:6]}.{cpf[6:9]}-{cpf[9:]}") == cpf
    assert tipo_documento(cpf) == "CPF"
    assert tipo_documento(cpf.lstrip("0")) is None  # se virasse número, perderia os zeros e falharia


def test_cnpj_numerico_e_alfanumerico():
    assert cnpj_valido("11222333000181")
    assert not cnpj_valido("11222333000182")
    # Exemplo de CNPJ alfanumérico publicado pela Receita Federal (IN RFB 2.229/2024)
    assert cnpj_valido("12ABC34501DE35")
    assert tipo_documento(limpar_documento("12.ABC.345/01DE-35")) == "CNPJ"
    assert not cnpj_valido("00000000000000")


@pytest.mark.parametrize("entrada,esperado", [
    ("1500,00", "1500.00"), ("1.500,00", "1500.00"), ("R$ 2.350,75", "2350.75"), ("1500.50", "1500.50"),
    ("0,10", "0.10"), ("1500", "1500.00"),
])
def test_valores_decimais_validos(entrada, esperado):
    v = parse_valor(entrada)
    assert isinstance(v, Decimal) and v == Decimal(esperado)


@pytest.mark.parametrize("entrada", ["1.500", "abc", "0", "-5,00", "10,123", "1.2.3", ""])
def test_valores_decimais_invalidos(entrada):
    with pytest.raises(ValueError):
        parse_valor(entrada)


def test_soma_decimal_sem_erro_de_ponto_flutuante():
    total = sum([parse_valor("0,10")] * 3, Decimal("0"))
    assert total == Decimal("0.30")  # com float seria 0.30000000000000004


def test_retorno_repetido_gera_nova_versao_sem_sobrescrever():
    """Retorno do fisco obtido duas vezes (ex.: consulta após queda) não pode travar o documento."""
    import uuid
    from app.services import storage
    rel = f"teste/{uuid.uuid4().hex}/x-procNFe.xml"
    assert storage.write_new_version(rel, b"<a>1</a>") == rel
    assert storage.write_new_version(rel, b"<a>1</a>") == rel  # idêntico: mesmo arquivo
    v2 = storage.write_new_version(rel, b"<a>2</a>")
    assert v2.endswith("x-procNFe-v2.xml")
    assert storage.read(rel) == b"<a>1</a>" and storage.read(v2) == b"<a>2</a>"
    import pytest
    with pytest.raises(FileExistsError):
        storage.write_once(rel, b"<a>3</a>")  # XML assinado continua estritamente imutável
