"""Adaptador NFS-e Nacional: capacidades do núcleo em app/services (emission, dps, sefin)."""
from .base import FiscalAdapter, registrar


class NFSeNacionalAdapter(FiscalAdapter):
    nome = "nfse_nacional"
    modelo = "NFSE"
    operacoes = frozenset({"validate", "build", "sign", "submit", "reconcile", "query", "event:cancelamento",
                           "render", "recorrencia"})


registrar(NFSeNacionalAdapter())
