# API local do CapCut

Edita projetos do CapCut (Mac) por fora, mexendo no `draft_info.json`. Validada no CapCut 9.9.0.

    ./capcut.py status                         versão do CapCut e projetos
    ./capcut.py operacoes                      tudo que um plano pode ter
    ./capcut.py falas bruto.mp4                trechos de fala do bruto
    ./capcut.py transcrever bruto.mp4          texto com o tempo de cada palavra
    ./capcut.py novo "Nome" --formato 9:16     projeto vazio
    ./capcut.py copiar "Nome" "Nome - teste"   duplica, sem encostar no original
    ./capcut.py ver "Nome"                     linha do tempo
    ./capcut.py aplicar "Nome" plano.json      roda o plano (--simular não grava)
    ./capcut.py ouvir "Nome"                   transcreve o vídeo já cortado
    ./capcut.py previa "Nome" saida.mp4        MP4 pra conferir, sem abrir o CapCut
    ./capcut.py exportar "Nome" saida.mp4      final em 1080p e 15 Mbps, sem abrir o CapCut
    ./capcut.py backups / restaurar "Nome"     volta uma versão

Plano de exemplo (tempos em segundos ou "mm:ss"):

    [{"op": "inserir", "arquivo": "/Volumes/SSD1TB/.../take1.mp4", "entrada": 2, "saida": 14.5},
     {"op": "cortar", "de": 4, "ate": 5.2},
     {"op": "zoom", "trecho": 2, "escala": 1.15},
     {"op": "legendar"},
     {"op": "trilha", "arquivo": "/.../musica.mp3"}]

Motion e b-roll: `camada` põe um vídeo por cima do principal no tempo `de`. Pra mudar o conteúdo, basta regravar o arquivo com o mesmo nome, com o projeto fechado.
`legendar` aceita `alturas` (altura por trecho) e `trocas` (correções só daquele vídeo).

Cor: `lut` aplica um .cube nos trechos da trilha principal (não pega nos motions); `limpar_lut` tira.

A ordem importa: cada operação vê o resultado da anterior. `cortar` fecha o buraco, então vários cortes vão do fim pro começo.

Regras: projeto aberto no CapCut não é tocado; o plano grava inteiro ou não grava; todo estado anterior vai pra `backups/`.
O tempo é encaixado no frame. Cada efeito nos outros trilhos (texto que saiu junto com o corte, por exemplo) aparece em `avisos`.

Testes: `python3.12 -m unittest discover -s testes` (rodam em pasta temporária).
Transcrição: `.venv` com mlx-whisper, usando o modelo já baixado em `~/.cache/huggingface`. Pra refazer:

    python3.12 -m venv .venv && .venv/bin/pip install --no-deps mlx-whisper && .venv/bin/pip install mlx numpy scipy numba tiktoken huggingface_hub more-itertools tqdm
