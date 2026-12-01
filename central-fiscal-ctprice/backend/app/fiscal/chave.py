"""Chave de acesso de 44 dígitos (NF-e/NFC-e/CT-e/MDF-e…):
cUF(2) + AAMM(4) + CNPJ(14) + mod(2) + serie(3) + nNF(9) + tpEmis(1) + cNF(8) + cDV(1).
cDV: módulo 11 com pesos 2..9 da direita para a esquerda; resto 0 ou 1 → 0.
"""
from __future__ import annotations

import datetime as dt
import secrets

CUF = {"RO": "11", "AC": "12", "AM": "13", "RR": "14", "PA": "15", "AP": "16", "TO": "17", "MA": "21", "PI": "22",
       "CE": "23", "RN": "24", "PB": "25", "PE": "26", "AL": "27", "SE": "28", "BA": "29", "MG": "31", "ES": "32",
       "RJ": "33", "SP": "35", "PR": "41", "SC": "42", "RS": "43", "MS": "50", "MT": "51", "GO": "52", "DF": "53"}


def dv_mod11(base: str) -> str:
    peso, soma = 2, 0
    for c in reversed(base):
        soma += (ord(c) - 48) * peso   # aceita CNPJ alfanumérico (valor = ASCII − 48)
        peso = 2 if peso == 9 else peso + 1
    r = soma % 11
    return "0" if r < 2 else str(11 - r)


def gerar_cnf(numero: int) -> str:
    while True:
        c = f"{secrets.randbelow(10**8):08d}"
        if int(c) != int(numero) and c != "00000000":
            return c


def montar(uf: str, emissao: dt.date, cnpj: str, modelo: str, serie: str | int, numero: int, tp_emis: str, cnf: str) -> str:
    base = f"{CUF[uf]}{emissao:%y%m}{cnpj:0>14}{int(modelo):02d}{int(serie):03d}{int(numero):09d}{tp_emis}{cnf}"
    if len(base) != 43:
        raise ValueError("Chave com tamanho inválido")
    return base + dv_mod11(base)


def valida(chave: str) -> bool:
    return len(chave) == 44 and chave[:43].isalnum() and chave[-1].isdigit() and dv_mod11(chave[:43]) == chave[-1]


def decompor(chave: str) -> dict:
    return {"cUF": chave[0:2], "AAMM": chave[2:6], "CNPJ": chave[6:20], "mod": chave[20:22], "serie": chave[22:25],
            "nNF": chave[25:34], "tpEmis": chave[34], "cNF": chave[35:43], "cDV": chave[43]}
