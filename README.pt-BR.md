# capcut-api

**Um motor de edição aberto que deixa scripts e agentes de IA editarem projetos reais de editores de vídeo, com segurança. Começa pelo CapCut.**

Português · [English](README.md)

> Estado: início (v0.1). Funciona no CapCut 9.9.0 para macOS. Já é usado em vídeos reais de clientes. Os comandos e campos estão em português por enquanto.

---

## O problema

Os editores de vídeo guardam a edição presa dentro do programa. Para cortar um trecho, pôr legenda ou acertar o volume da música, alguém precisa sentar na frente da linha do tempo e clicar. Agentes de IA já escrevem código, mas não conseguem entregar ao editor um projeto que ele continue trabalhando.

O caminho comum é renderizar um MP4 pronto com ffmpeg ou um motor de templates. Isso joga fora o que o editor mais precisa: **um projeto que ele ainda pode abrir, ajustar e aprovar no próprio programa.**

## O que o capcut-api faz

Lê e grava direto o arquivo de projeto do CapCut (`draft_info.json`), sem abrir o app. Um script ou um agente descreve a edição como um **plano**, uma lista de operações em JSON. O motor confere o plano, aplica e salva um projeto normal do CapCut. O editor abre no CapCut e segue trabalhando como se ele mesmo tivesse montado.

```text
bruto ──► detecção de fala + transcrição ──► plano JSON (feito por uma pessoa ou um agente)
                                                   │
                                                   ▼
                 capcut.py aplicar  ──►  conferência · backup · gravação atômica
                                                   │
                                                   ▼
        projeto do CapCut, aberto e aprovado por uma pessoa  ──►  prévia / export final (ffmpeg)
```

### O que já faz

- **Projetos:** cria projeto vazio (9:16, 16:9, 1:1, 4:5), duplica, lista e mostra a linha do tempo em JSON.
- **Corte:** insere, corta um intervalo e fecha o buraco, divide, apara, remove e reordena trechos.
- **Enquadramento:** zoom e posição por trecho.
- **Legenda a partir da fala:** transcrição local com Whisper (MLX), palavras agrupadas em linhas curtas, glossário de nomes próprios, correções só de um vídeo e altura da legenda por parte do vídeo.
- **Música e som:** trilha com o volume calculado para ficar um tanto de LU abaixo da voz, medido em LUFS. Fades e efeitos sonoros.
- **Camadas:** motion e b-roll por cima da trilha principal, mudos por padrão.
- **Cor:** LUT `.cube` nos trechos ou numa camada de ajuste.
- **Conferência sem abrir o app:** `ouvir` transcreve o vídeo como ficou depois dos cortes, para ver se algum corte comeu palavra. `previa` gera um MP4 rápido.
- **Export final:** 1080p e 15 Mbps pelo ffmpeg. Foi comparado com um export real do CapCut do mesmo reel: cor e volume saíram iguais.

### Feito para agentes

O projeto parte do princípio de que quem roda os comandos pode ser um agente de IA, e não só uma pessoa:

| Garantia | Como |
|---|---|
| **Nunca mexe em projeto aberto** | Se o CapCut está com o projeto aberto (arquivo `.locked` e app rodando), toda gravação é recusada. |
| **Tudo ou nada** | O plano inteiro é conferido antes de gravar (operação que não existe, campo errado, sobreposição, mídia passando do fim). Se um passo falha, nada é salvo. |
| **Sempre dá para voltar** | Toda gravação guarda o estado anterior em `backups/`. `restaurar` volta. |
| **Ensaio** | `aplicar --simular` roda o plano e mostra o resultado sem gravar. |
| **Sem disputa com o app** | Se o arquivo mudou enquanto o plano rodava, a gravação para. Grava num arquivo temporário e só depois troca. |
| **Nada escondido** | Quando um corte também mexe em texto ou áudio de outros trilhos, isso aparece em `avisos`. |
| **Preciso no frame** | Todo tempo é encaixado num frame do projeto. |
| **Fácil de descobrir** | `operacoes` lista cada operação com campos e descrição, para o agente descobrir a API sozinho. |
| **Honesto sobre o limite** | O export recusa projeto com efeito, transição, keyframe ou filtro do CapCut que ele não sabe desenhar, em vez de entregar um vídeo errado. |

---

## Requisitos

- macOS com Apple Silicon (a transcrição usa MLX)
- CapCut desktop **9.9.0** (outras versões geram um aviso)
- Python 3.12 e ffmpeg do Homebrew (`/opt/homebrew/bin`)
- Para transcrição, legenda, prévia e export: um `.venv` com `mlx-whisper` e Pillow, e o modelo `mlx-community/whisper-large-v3-turbo` baixado

```bash
brew install python@3.12 ffmpeg
git clone https://github.com/BrunnoMatias/capcut-api.git
cd capcut-api
python3.12 -m venv .venv
.venv/bin/pip install --no-deps mlx-whisper
.venv/bin/pip install mlx numpy scipy numba tiktoken huggingface_hub more-itertools tqdm pillow
```

A transcrição roda offline (`HF_HUB_OFFLINE=1`). Baixe o modelo uma vez antes:

```bash
.venv/bin/python -c "from huggingface_hub import snapshot_download; snapshot_download('mlx-community/whisper-large-v3-turbo')"
```

Variáveis de ambiente opcionais:

| Variável | Padrão |
|---|---|
| `CAPCUT_RAIZ` | `~/Movies/CapCut/User Data/Projects/com.lveditor.draft` |
| `CAPCUT_BACKUPS` | `backups/` dentro do repositório |

## Uso

```text
./capcut.py status                         versão do CapCut, projetos e quais estão abertos
./capcut.py operacoes                      tudo que um plano pode ter
./capcut.py falas bruto.mp4                trechos de fala do bruto
./capcut.py transcrever bruto.mp4          texto com o tempo de cada palavra
./capcut.py novo "Nome" --formato 9:16     projeto vazio
./capcut.py copiar "Nome" "Nome - teste"   duplica, sem encostar no original
./capcut.py ver "Nome"                     linha do tempo em JSON
./capcut.py aplicar "Nome" plano.json      roda o plano (--simular não grava; "-" lê do stdin)
./capcut.py ouvir "Nome"                   transcreve o vídeo como está cortado
./capcut.py previa "Nome" saida.mp4        MP4 de prévia, sem abrir o CapCut
./capcut.py exportar "Nome" saida.mp4      final em 1080p e 15 Mbps
./capcut.py backups "Nome"                 lista os backups
./capcut.py restaurar "Nome" [backup]      volta para um backup (o último, se não disser qual)
```

A saída é JSON, para outros programas lerem.

### Um plano

Tempos em segundos ou `"mm:ss"`. Um `trecho` é o número dele na trilha principal, a partir de 1, ou o começo do id.

```json
[
  {"op": "inserir", "arquivo": "/Volumes/SSD/take1.mp4", "entrada": 2, "saida": 14.5},
  {"op": "cortar", "de": 4, "ate": 5.2},
  {"op": "zoom", "trecho": 2, "escala": 1.15},
  {"op": "camada", "arquivo": "/caminho/motion-01.mov", "de": "0:03.2"},
  {"op": "legendar", "trocas": {"open ai": "OpenAI"}},
  {"op": "trilha", "arquivo": "/caminho/musica.mp3", "abaixo_da_voz": 15},
  {"op": "lut", "arquivo": "~/Movies/CapCut/User Data/Resources/Lut/Quente/Quente.cube", "intensidade": 0.8}
]
```

A ordem importa: cada operação vê o resultado da anterior. `cortar` fecha o buraco, então vários cortes vão do fim para o começo.

### Operações

| Operação | O que faz |
|---|---|
| `inserir` | Põe um arquivo na trilha principal, de `entrada` a `saida` do bruto |
| `remover` | Tira um trecho e fecha o buraco |
| `dividir` | Divide o trecho no tempo `em` |
| `cortar` | Tira tudo entre `de` e `ate` e fecha o buraco |
| `aparar` | Muda a entrada ou a saída de um trecho |
| `mover` | Leva um trecho para outra posição |
| `zoom` | Escala e posição (x e y de -1 a 1) |
| `volume` | Volume em dB, ou mudo |
| `camada` / `limpar_camadas` | Vídeo ou imagem por cima da trilha principal (motion, b-roll) |
| `som` / `limpar_sons` | Efeito sonoro num tempo |
| `legenda` / `limpar_legendas` | Uma legenda avulsa, no estilo do `estilo.json` |
| `legendar` | Refaz todas as legendas a partir da fala do vídeo cortado |
| `trilha` | Música de fundo, com o volume calculado pela voz |
| `lut` / `limpar_lut` | LUT nos trechos |
| `camada_ajuste` | Camada de ajuste com LUT, abaixo dos motions |

`./capcut.py operacoes` mostra os campos exatos de cada uma.

### Arquivos de configuração

- `estilo.json`: fonte, tamanho, cor, contorno, posição e largura da legenda.
- `glossario.json`: nomes que a transcrição precisa escrever certo, e correções gerais (`"open ai" → "OpenAI"`). O do repositório é um exemplo. Ponha o seu em `glossario.local.json` (fica fora do Git): quando ele existe, é usado no lugar.

## Testes

```bash
python3.12 -m unittest discover -s testes
```

41 testes. Rodam numa pasta temporária e nunca encostam nos seus projetos de verdade.

## O que ainda não faz

- Efeito, transição, legenda animada e máscara do CapCut.
- Dividir trecho com keyframe ou velocidade alterada (recusa, para não estragar o projeto).
- Projeto com mais de uma linha do tempo (pasta `Timelines/`).
- Prévia de linha do tempo longa em 4K: o ffmpeg abre todos os clipes de uma vez e pode falhar.
- Windows, e versões do CapCut diferentes da 9.9.0.

---

## Para onde vai: um motor, vários editores

O CapCut é o primeiro alvo porque é o editor que a maioria dos criadores de vídeo curto usa, e o projeto dele é JSON em texto aberto. Mas a ideia central não depende do CapCut: **um modelo de linha do tempo, um conjunto de operações seguras e adaptadores que leem e gravam o formato de cada editor.**

```text
                 ┌──────────────────────────────┐
  agentes ──►    │  plano JSON  ·  ops seguras  │   conferência · backups · trava
  scripts ──►    │  linha do tempo neutra       │   transcrição · loudness
                 └──────────────┬───────────────┘
        ┌──────────────┬────────┴──────┬───────────────┬──────────────┐
     CapCut      DaVinci Resolve   Premiere Pro    Final Cut Pro    Kdenlive /
  (draft_info)   (API de script)  (XML / FCPXML)     (FCPXML)      Shotcut (MLT)
```

Roadmap (planejado, ainda não feito):

1. **Separar o núcleo do adaptador do CapCut.** Hoje o `capcut.py` faz as duas coisas. A meta é uma linha do tempo neutra com operações que valem para ela, e o CapCut como um adaptador.
2. **API em inglês**, mantendo os nomes em português como apelidos.
3. **Testes que não precisam de Mac** (formato e operações em arquivos de exemplo), com CI.
4. **Importar e exportar [OpenTimelineIO](https://opentimelineio.readthedocs.io/)**, para chegar aos editores que ele já suporta.
5. **Adaptador do DaVinci Resolve** pela API de script oficial.
6. **Um servidor MCP** para qualquer agente (Codex, Claude e outros) usar as operações como ferramentas.
7. **Acompanhar o formato** a cada versão nova do CapCut, com arquivos de exemplo e uma lista de versões conferidas.

## Por que importa

- **Para editores:** o agente faz o trabalho lento e repetitivo (cortar silêncio, legendar, acertar o volume da música, encaixar b-roll). A pessoa fica com as decisões criativas e a aprovação final, no próprio programa.
- **Para agentes:** um jeito seguro e fácil de descobrir para editar projetos reais, em vez de gerar um MP4 que ninguém consegue mudar.
- **Para o ecossistema:** uma camada aberta em que a segurança vem primeiro (trava, gravação atômica, backup, ensaio), para que editar um arquivo de projeto possa ficar com um agente sem arriscar o trabalho de ninguém.

## Contribuindo

O projeto é novo e precisa de ajuda com:

- Conferir o formato em outras versões do CapCut, e no Windows
- Transformar a lógica do CapCut num adaptador
- Arquivos de exemplo e testes que rodem sem o CapCut instalado
- Traduzir a API e as mensagens para o inglês

Abra uma issue contando o que quer mudar antes de mandar um PR grande.

## Aviso

Projeto independente. Não tem ligação, endosso ou suporte do CapCut ou da ByteDance. "CapCut" é marca do seu dono. A ferramenta edita arquivos de projeto no seu próprio computador. Trabalhe sempre numa cópia de projetos importantes (`copiar`). Uma atualização do CapCut pode mudar o formato.

## Licença

[MIT](LICENSE)

## Autor

Brunno Matias, editor de vídeo e motion designer no Estúdio VIZTA.
