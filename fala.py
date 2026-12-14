"""Transcrição e detecção de fala. Roda no .venv; quem chama é o capcut.py.

fala.py transcrever <arquivo>      -> {"texto", "palavras": [{"t", "a", "b"}]}
fala.py falas <arquivo> [pausa]    -> {"falas": [{"a", "b"}]}
"""
import json, os, re, subprocess, sys
from pathlib import Path

os.environ.setdefault("HF_HUB_OFFLINE", "1")
import numpy as np

AQUI = Path(__file__).resolve().parent
MODELO = "mlx-community/whisper-large-v3-turbo"
TAXA = 16000
# glossario.local.json (fora do Git) tem prioridade sobre o exemplo do repo
GLOSSARIO = json.loads(next(p for p in (AQUI / "glossario.local.json", AQUI / "glossario.json") if p.exists()).read_text())


def carregar(arquivo):
    r = subprocess.run(["/opt/homebrew/bin/ffmpeg", "-v", "error", "-i", arquivo, "-vn", "-ac", "1", "-ar", str(TAXA), "-f", "s16le", "-"], capture_output=True)
    if r.returncode:
        sys.exit(r.stderr.decode()[-400:])
    return np.frombuffer(r.stdout, np.int16).astype(np.float32) / 32768


def falas(som, pausa=0.35, antes=0.05, depois=0.07):
    """Trechos de fala pela energia do som (janelas de 10 ms), com a folga do playbook de corte."""
    jan = TAXA // 100
    n = len(som) // jan
    if not n:
        return []
    db = 20 * np.log10(np.sqrt((som[:n * jan].reshape(n, jan) ** 2).mean(1)) + 1e-7)
    piso, topo = np.percentile(db, 10), np.percentile(db, 95)
    if topo < -60:
        return []
    ativo = db > max(piso + 0.35 * (topo - piso), topo - 35)
    blocos = []
    for i in np.flatnonzero(ativo):
        if blocos and (i - blocos[-1][1]) * 0.01 <= pausa:
            blocos[-1][1] = int(i) + 1
        else:
            blocos.append([int(i), int(i) + 1])
    total = len(som) / TAXA
    return [{"a": round(max(0, a * 0.01 - antes), 3), "b": round(min(total, b * 0.01 + depois), 3)} for a, b in blocos if b - a >= 8]


def corrigir(palavras):
    """Troca nomes próprios pelo glossário, inclusive quando o Whisper separou em duas palavras."""
    regras = {k.lower(): v for k, v in GLOSSARIO["trocas"].items()}
    limpa = lambda t: re.sub(r"[^\w-]", "", t.lower())
    saida, i = [], 0
    while i < len(palavras):
        for n in (2, 1):
            grupo = palavras[i:i + n]
            chave = " ".join(limpa(p["t"]) for p in grupo)
            if len(grupo) == n and chave in regras:
                fim = re.search(r"[^\w]*$", grupo[-1]["t"]).group()
                partes = regras[chave].split(" ")
                if len(partes) == n:
                    for p, t in zip(grupo, partes):
                        saida.append({**p, "t": t})
                    saida[-1]["t"] += fim
                else:
                    saida.append({"t": regras[chave] + fim, "a": grupo[0]["a"], "b": grupo[-1]["b"]})
                i += n
                break
        else:
            saida.append(palavras[i])
            i += 1
    return saida


def transcrever(arquivo):
    import mlx_whisper
    som = carregar(arquivo)
    blocos = falas(som)
    if not blocos:
        return {"texto": "", "palavras": []}
    dica = "Nomes citados: " + ", ".join(GLOSSARIO["nomes"]) + "."
    r = mlx_whisper.transcribe(som, path_or_hf_repo=MODELO, language="pt", word_timestamps=True, condition_on_previous_text=False,
                               initial_prompt=dica, verbose=None)
    palavras = [{"t": w["word"].strip(), "a": round(float(w["start"]), 3), "b": round(float(w["end"]), 3)}
                for s in r["segments"] for w in s.get("words", []) if w["word"].strip()]
    palavras = corrigir(palavras)
    # o Whisper adianta o começo da palavra que vem depois de uma pausa; puxa pro começo real da fala
    for p in palavras:
        for bl in blocos:
            if p["a"] < bl["a"] < p["b"]:
                p["a"] = bl["a"]
    return {"texto": " ".join(p["t"] for p in palavras), "palavras": palavras}


if __name__ == "__main__":
    cmd, arq, *resto = sys.argv[1:]
    if cmd == "transcrever":
        r = transcrever(arq)
    elif cmd == "falas":
        r = {"falas": falas(carregar(arq), float(resto[0]) if resto else 0.35)}
    else:
        sys.exit(f"comando desconhecido: {cmd}")
    print(json.dumps(r, ensure_ascii=False))
