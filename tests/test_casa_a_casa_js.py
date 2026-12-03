"""Roda no pytest (e portanto no CI) os testes em JavaScript do Casa a Casa e do service worker.

São rápidos e determinísticos (Node puro, sem navegador). Sem Node instalado, o arquivo é pulado.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

PASTA = Path(__file__).resolve().parent
ARQUIVOS = [
    "test_casa_a_casa_model.js",
    "test_casa_a_casa_requests.js",
    "test_casa_a_casa_impressao.js",
    "test_service_worker_casa_a_casa.js",
]
NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="Node.js não instalado")
@pytest.mark.parametrize("arquivo", ARQUIVOS)
def test_javascript_do_casa_a_casa(arquivo):
    resultado = subprocess.run([NODE, str(PASTA / arquivo)], capture_output=True, text=True, timeout=120)
    assert resultado.returncode == 0, (resultado.stdout + resultado.stderr)[-4000:]
