#!/opt/homebrew/bin/python3.12
"""API local pra editar projetos do CapCut (Mac) por fora. Validada no CapCut 9.9.0.

Uso: capcut.py <comando> ...   (capcut.py --help)

Regras de segurança, que valem pra todo comando que grava:
- projeto aberto no CapCut não é tocado;
- antes de gravar, o estado anterior vai pra backups/;
- o plano inteiro é validado antes; se algo falha, nada é gravado.
"""
import argparse, copy, inspect, json, math, os, re, shutil, subprocess, sys, tempfile, time, uuid
from pathlib import Path

AQUI = Path(__file__).resolve().parent
RAIZ = Path(os.environ.get("CAPCUT_RAIZ", Path.home() / "Movies/CapCut/User Data/Projects/com.lveditor.draft"))
BACKUPS = Path(os.environ.get("CAPCUT_BACKUPS", AQUI / "backups"))
BASE = AQUI / "base"
VENV = AQUI / ".venv/bin/python"
FFMPEG, FFPROBE = "/opt/homebrew/bin/ffmpeg", "/opt/homebrew/bin/ffprobe"
VERSAO_VALIDADA = "9.9."
MI = 1_000_000                                   # o CapCut conta em microssegundos
PLACEHOLDER = re.compile(r"##_draftpath_placeholder_[0-9A-Fa-f-]+_##")
LEGENDAS, TRILHA = "Legendas Claude", "Trilha Claude"
FORMATOS = {"9:16": (1080, 1920), "16:9": (1920, 1080), "1:1": (1080, 1080), "4:5": (1080, 1350)}
IMAGENS = {".jpg", ".jpeg", ".png", ".webp", ".heic"}


class Erro(Exception):
    pass


uid = lambda: str(uuid.uuid4()).upper()


def segundos(v):
    """Aceita 12.5, "12.5", "1:02.5" ou "0:01:02.5"."""
    if isinstance(v, (int, float)):
        return float(v)
    total = 0.0
    for parte in str(v).replace(",", ".").split(":"):
        total = total * 60 + float(parte)
    return total


def relogio(us):
    s = us / MI
    return f"{int(s // 60):02d}:{s % 60:06.3f}"


def rodar(cmd):
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True)
    if r.returncode:
        raise Erro(f"{Path(str(cmd[0])).name} falhou: {(r.stderr or r.stdout).strip()[-600:]}")
    return r


def capcut_rodando():
    return "/CapCut.app/Contents/MacOS/CapCut" in subprocess.run(["ps", "-axo", "comm"], capture_output=True, text=True).stdout


def sondar(arquivo):
    p = Path(arquivo).expanduser()
    if not p.is_file():
        raise Erro(f"arquivo não encontrado: {p}")
    j = json.loads(rodar([FFPROBE, "-v", "error", "-show_streams", "-show_format", "-of", "json", p]).stdout)
    v = next((s for s in j["streams"] if s["codec_type"] == "video" and not s.get("disposition", {}).get("attached_pic")), None)
    a = any(s["codec_type"] == "audio" for s in j["streams"])
    larg, alt = (v["width"], v["height"]) if v else (0, 0)
    giro = next((int(x["rotation"]) for x in (v or {}).get("side_data_list", []) if "rotation" in x), 0)
    if abs(giro) % 180 == 90:
        larg, alt = alt, larg
    foto = p.suffix.lower() in IMAGENS
    dur = 0.0 if foto else float(j["format"].get("duration", 0))
    if not foto and dur <= 0:
        raise Erro(f"não consegui ler a duração de {p}")
    return {"path": str(p.resolve()), "nome": p.name, "dur": dur, "w": larg, "h": alt, "audio": a, "video": bool(v), "foto": foto}


def lufs(arquivo, ini=None, dur=None):
    corte = (["-ss", ini] if ini is not None else []) + (["-t", dur] if dur is not None else [])
    r = rodar([FFMPEG, "-hide_banner", "-nostats", *corte, "-i", arquivo, "-vn", "-af", "ebur128", "-f", "null", "-"])
    achou = re.findall(r"I:\s+(-?[\d.]+|-inf) LUFS", r.stderr)
    if not achou or achou[-1] == "-inf" or float(achou[-1]) <= -69:
        return None
    return float(achou[-1])


class Projeto:
    def __init__(self, nome):
        if not nome or "/" in nome or nome.startswith("."):
            raise Erro(f"nome de projeto inválido: {nome!r}")
        self.nome, self.pasta = nome, RAIZ / nome
        self.arq = self.pasta / "draft_info.json"
        if not self.arq.is_file():
            raise Erro(f"projeto não encontrado: {nome}. Existem: {', '.join(listar()) or 'nenhum'}")
        bruto = self.arq.read_bytes()
        try:
            self.d = json.loads(bruto)
        except ValueError:
            raise Erro("o CapCut gravou esse projeto num formato que não é texto aberto; não vou mexer")
        self._lido = bruto
        self.m = self.d["materials"]
        self.fps = self.d.get("fps") or 30.0
        self.avisos = []
        versao = (self.d.get("last_modified_platform") or {}).get("app_version", "")
        if versao and not versao.startswith(VERSAO_VALIDADA):
            self.avisos.append(f"projeto salvo pelo CapCut {versao}; a API foi validada no {VERSAO_VALIDADA}x")
        if (self.pasta / "Timelines").is_dir():
            raise Erro("esse projeto tem mais de uma linha do tempo (pasta Timelines), formato que ainda não testei")

    # ---------- leitura ----------
    def q(self, s):
        """Segundos -> microssegundos, encaixado no frame."""
        return self.frame(round(segundos(s) * self.fps))

    def frame(self, n):
        return round(n * MI / self.fps)

    def nframes(self, us):
        return round(us * self.fps / MI)

    @property
    def trilhos(self):
        return self.d["tracks"]

    @property
    def principal(self):
        for t in self.trilhos:
            if t["type"] == "video":
                return t
        t = self._trilho_novo("video")
        self.trilhos.insert(0, t)
        return t

    @property
    def trechos(self):
        self.principal["segments"].sort(key=lambda s: s["target_timerange"]["start"])
        return self.principal["segments"]

    @property
    def fim(self):
        return max((self._fim(s) for s in self.trechos), default=0)

    @staticmethod
    def _ini(s):
        return s["target_timerange"]["start"]

    @staticmethod
    def _fim(s):
        return s["target_timerange"]["start"] + s["target_timerange"]["duration"]

    def material(self, mid):
        for tipo, lista in self.m.items():
            for x in lista if isinstance(lista, list) else []:
                if isinstance(x, dict) and x.get("id") == mid:
                    return tipo, x
        return None, None

    def caminho(self, mat):
        return PLACEHOLDER.sub(lambda _: str(self.pasta), mat.get("path") or "")

    def trecho(self, ref):
        """Trecho da trilha principal por número (1, 2, 3...) ou pelo começo do id."""
        segs = self.trechos
        if str(ref).isdigit() and len(str(ref)) < 6:
            if not 1 <= int(ref) <= len(segs):
                raise Erro(f"trecho {ref} não existe; o projeto tem {len(segs)}")
            return segs[int(ref) - 1]
        achou = [s for s in segs if s["id"].lower().startswith(str(ref).lower())]
        if len(achou) != 1:
            raise Erro(f"trecho {ref!r}: {'nenhum' if not achou else 'mais de um'} encontrado")
        return achou[0]

    def texto(self, mat):
        try:
            return json.loads(mat["content"])["text"]
        except (ValueError, KeyError, TypeError):
            return mat.get("content") or ""

    def resumo(self):
        saida = {"projeto": self.nome, "fps": self.fps, "tela": [self.d["canvas_config"]["width"], self.d["canvas_config"]["height"]],
                 "duracao": round(self.fim / MI, 3), "aberto_no_capcut": self.travado(), "trilhos": [], "avisos": self.avisos}
        for t in self.trilhos:
            itens = []
            for n, s in enumerate(sorted(t["segments"], key=self._ini), 1):
                tipo, mat = self.material(s["material_id"])
                f = s.get("source_timerange")
                it = {"n": n, "id": s["id"][:8], "ini": round(self._ini(s) / MI, 3), "fim": round(self._fim(s) / MI, 3)}
                if tipo in ("videos", "audios"):
                    it["arquivo"] = mat.get("material_name") or mat.get("name")
                    it["bruto"] = [round(f["start"] / MI, 3), round((f["start"] + f["duration"]) / MI, 3)] if f else None
                    it["volume"] = round(s.get("volume", 1), 3)
                    if s.get("clip"):
                        it["zoom"] = s["clip"]["scale"]["x"]
                    if s.get("speed", 1) != 1:
                        it["velocidade"] = s["speed"]
                elif tipo == "texts":
                    it["texto"] = self.texto(mat)
                else:
                    it["tipo"] = tipo
                itens.append(it)
            saida["trilhos"].append({"tipo": t["type"], "nome": t.get("name") or "", "principal": t is self.principal, "itens": itens})
        return saida

    # ---------- gravação ----------
    def travado(self):
        return (self.pasta / ".locked").exists() and capcut_rodando()

    def validar(self):
        erros = []
        for t in self.trilhos:
            ant = 0
            for s in sorted(t["segments"], key=self._ini):
                onde = f"{t['type']} em {relogio(self._ini(s))}"
                if self._ini(s) < 0 or s["target_timerange"]["duration"] <= 0:
                    erros.append(f"{onde}: duração ou início inválido")
                if self._ini(s) < ant - 1:
                    erros.append(f"{onde}: sobrepõe o item anterior do mesmo trilho")
                ant = self._fim(s)
                tipo, mat = self.material(s["material_id"])
                if not mat:
                    erros.append(f"{onde}: material não existe")
                    continue
                f = s.get("source_timerange")
                if tipo in ("videos", "audios"):
                    if not Path(self.caminho(mat)).exists():
                        self.avisos.append(f"{onde}: mídia fora do lugar ({self.caminho(mat)})")
                    if mat.get("type") != "photo" and f and mat.get("duration") and f["start"] + f["duration"] > mat["duration"] + self.frame(1):
                        erros.append(f"{onde}: passa do fim do arquivo")
        if erros:
            raise Erro("plano inválido, nada foi gravado:\n- " + "\n- ".join(erros))

    def backup(self):
        pasta = BACKUPS / self.nome / time.strftime("%Y%m%d-%H%M%S")
        n, base = 2, pasta
        while pasta.exists():
            pasta, n = Path(f"{base}-{n}"), n + 1
        pasta.mkdir(parents=True)
        (pasta / "draft_info.json").write_bytes(self._lido)
        for f in ("draft_meta_info.json",):
            if (self.pasta / f).exists():
                shutil.copy2(self.pasta / f, pasta / f)
        return pasta.name

    def salvar(self):
        self._ajustar_trilha()
        self.d["duration"] = max((self._fim(s) for t in self.trilhos for s in t["segments"]), default=0)
        for t in self.trilhos:
            if t["type"] == "audio" and t["segments"] and max(map(self._fim, t["segments"])) > self.fim + self.frame(1):
                self.avisos.append(f"o áudio {t.get('name') or ''} passa do fim do vídeo".replace("  ", " "))
        self.validar()
        if self.travado():
            raise Erro(f"o projeto {self.nome} está aberto no CapCut; fecha ele (volta pra tela inicial) e tenta de novo")
        if self.arq.read_bytes() != self._lido:
            raise Erro("o projeto mudou enquanto eu trabalhava; nada foi gravado, é só repetir")
        guardado = self.backup()
        novo = json.dumps(self.d, ensure_ascii=False, separators=(",", ":")).encode()
        meta = self.pasta / "draft_meta_info.json"
        gravar = {self.arq: novo, self.pasta / "template-2.tmp": novo}
        if meta.exists():
            j = json.loads(meta.read_text())
            j.update(tm_duration=self.d["duration"], tm_draft_modified=time.time_ns() // 1000, draft_timeline_materials_size_=len(novo))
            gravar[meta] = json.dumps(j, ensure_ascii=False, separators=(",", ":")).encode()
        for destino, dados in gravar.items():
            tmp = destino.with_name(destino.name + ".claude-tmp")
            tmp.write_bytes(dados)
            os.replace(tmp, destino)
        self._lido = novo
        return guardado

    # ---------- peças ----------
    def _trilho_novo(self, tipo, nome=""):
        return {"id": uid(), "type": tipo, "attribute": 0, "flag": 0, "is_default_name": not nome, "name": nome, "segments": []}

    def _trilho(self, tipo, nome):
        for t in self.trilhos:
            if t["type"] == tipo and t.get("name") == nome:
                return t
        t = self._trilho_novo(tipo, nome)
        self.trilhos.append(t)
        return t

    def _trilho_livre(self, tipo, nome, ini, fim):
        """Primeiro trilho com esse nome (ou "nome 2", "nome 3"...) que tem o espaço vago."""
        for n in range(1, 50):
            t = self._trilho(tipo, nome if n == 1 else f"{nome} {n}")
            if all(self._fim(s) <= ini or self._ini(s) >= fim for s in t["segments"]):
                return t

    def _limpar(self, tipo, nome):
        eh = lambda t: t["type"] == tipo and re.fullmatch(re.escape(nome) + r"( \d+)?", t.get("name") or "")
        sai = [t for t in self.trilhos if eh(t) and not (tipo == "video" and t is self.principal)]
        self.d["tracks"] = [t for t in self.trilhos if t not in sai]
        return sum(len(t["segments"]) for t in sai)

    def _velocidade(self):
        i = uid()
        self.m["speeds"].append({"id": i, "type": "speed", "mode": 0, "speed": 1.0, "curve_speed": None})
        return i

    def _segmento(self, mat, ini, dur, fonte=None, extras=(), ordem=0, volume=1.0, escala=1.0, x=0.0, y=0.0, clip=True):
        return {"id": uid(), "material_id": mat, "target_timerange": {"start": ini, "duration": dur},
                "source_timerange": {"start": fonte, "duration": dur} if fonte is not None else None,
                "extra_material_refs": list(extras), "render_index": ordem, "track_render_index": 0, "track_attribute": 0,
                "clip": {"alpha": 1.0, "flip": {"horizontal": False, "vertical": False}, "rotation": 0.0,
                         "scale": {"x": escala, "y": escala}, "transform": {"x": x, "y": y}} if clip else None,
                "uniform_scale": {"on": True, "value": 1.0} if clip else None, "speed": 1.0, "volume": volume,
                "last_nonzero_volume": volume or 1.0, "visible": True, "reverse": False, "group_id": "",
                "enable_adjust": True, "enable_color_curves": True, "enable_color_wheels": True, "enable_lut": True,
                "hdr_settings": {"intensity": 1.0, "mode": 1, "nits": 1000}, "common_keyframes": [], "keyframe_refs": []}

    def _midia(self, info):
        for v in self.m["videos"]:
            if self.caminho(v) == info["path"]:
                return v["id"]
        i = uid()
        self.m["videos"].append({
            "id": i, "type": "photo" if info["foto"] else "video", "path": info["path"], "material_name": info["nome"],
            "material_id": "", "local_material_id": "", "category_id": "", "category_name": "local", "check_flag": 63487,
            "duration": 10_800 * MI if info["foto"] else math.floor(info["dur"] * MI), "width": info["w"], "height": info["h"],
            "has_audio": info["audio"], "crop_ratio": "free", "crop_scale": 1.0,
            "crop": {f"{v}_{h}_{e}": float((e == "x" and h == "right") or (e == "y" and v == "lower"))
                     for v in ("upper", "lower") for h in ("left", "right") for e in "xy"}})
        return i

    @staticmethod
    def _livre(s, acao):
        if s.get("common_keyframes"):
            raise Erro(f"esse trecho tem keyframe; não vou {acao} pra não estragar a animação")
        if s.get("speed", 1) != 1:
            raise Erro(f"esse trecho tem velocidade alterada; ainda não sei {acao} assim")

    # ---------- efeito nos outros trilhos ----------
    def _trilhos_que_andam(self):
        self.principal                                     # garante que existe
        return [t for t in self.trilhos if not (t["type"] == "audio" and t.get("name") == TRILHA)]

    def _abrir_espaco(self, a, dur):
        for t in self._trilhos_que_andam():
            for s in t["segments"]:
                if self._ini(s) >= a:
                    s["target_timerange"]["start"] += dur

    def _fechar_espaco(self, a, b):
        """Tira [a, b) da linha do tempo e puxa o que vem depois, em todos os trilhos."""
        corte = b - a
        mapa = lambda t: t if t <= a else (a if t < b else t - corte)
        for t in self._trilhos_que_andam():
            fica = []
            for s in sorted(t["segments"], key=self._ini):
                ini, fim = self._ini(s), self._fim(s)
                if ini >= b:
                    s["target_timerange"]["start"] = ini - corte
                elif t is self.principal:
                    if ini >= a and fim <= b:
                        continue
                elif fim > a and t["type"] == "text":
                    ni, nf = mapa(ini), mapa(fim)
                    if nf <= ni:
                        _, mat = self.material(s["material_id"])
                        self.avisos.append(f"texto que caía no trecho cortado saiu junto: {self.texto(mat or {})!r}")
                        continue
                    s["target_timerange"] = {"start": ni, "duration": nf - ni}
                elif ini >= a:
                    if fim <= b:
                        self.avisos.append(f"item de {t['type']} em {relogio(ini)} caía no trecho cortado e saiu junto")
                        continue
                    s["target_timerange"]["start"] = a
                    self.avisos.append(f"item de {t['type']} em {relogio(ini)} foi puxado pro ponto do corte; confere")
                elif fim > a and t["type"] not in ("audio", "text"):
                    self.avisos.append(f"item de {t['type']} em {relogio(ini)} atravessa o corte; confere a sincronia")
                fica.append(s)
            t["segments"] = fica

    # ---------- operações ----------
    def op_inserir(self, arquivo, entrada=0, saida=None, posicao=None, zoom=1.0, x=0.0, y=0.0, volume_db=0.0):
        """Põe um arquivo na trilha principal, do ponto `entrada` ao `saida` do bruto."""
        info = sondar(arquivo)
        if not info["video"]:
            raise Erro(f"{info['nome']} não tem imagem; pra música usa a operação trilha")
        if info["foto"] and saida is None:
            saida = segundos(entrada) + 3
        f0 = self.nframes(segundos(entrada) * MI)
        f1 = self.nframes(segundos(saida) * MI) if saida is not None else math.floor(info["dur"] * self.fps)
        if f1 <= f0:
            raise Erro(f"{info['nome']}: saída antes da entrada")
        segs = self.trechos
        pos = len(segs) if posicao is None else max(0, min(len(segs), int(posicao) - 1))
        ini = self._ini(segs[pos]) if pos < len(segs) else self.fim
        dur = self.frame(f1) - self.frame(f0)
        if pos < len(segs):
            self._abrir_espaco(ini, dur)
        extras = [self._velocidade()]
        s = self._segmento(self._midia(info), ini, dur, self.frame(f0), extras, 0, 10 ** (volume_db / 20), zoom, x, y)
        self.principal["segments"].append(s)
        if not self.d["canvas_config"].get("width"):
            self.d["canvas_config"].update(width=info["w"], height=info["h"])
        return f"inseri {info['nome']} ({dur / MI:.2f} s) em {relogio(ini)}"

    def op_remover(self, trecho):
        """Tira um trecho da trilha principal e fecha o buraco."""
        s = self.trecho(trecho)
        a, b = self._ini(s), self._fim(s)
        self._fechar_espaco(a, b)
        return f"removi o trecho de {relogio(a)} a {relogio(b)}"

    def op_dividir(self, trecho=None, em=None):
        """Divide em dois o trecho que está no tempo `em` da linha do tempo."""
        if em is None:
            raise Erro("dividir: falta o tempo em")
        p = self.q(em)
        s = self.trecho(trecho) if trecho is not None else next((x for x in self.trechos if self._ini(x) < p < self._fim(x)), None)
        if s is None or not self._ini(s) < p < self._fim(s):
            return f"nada a dividir em {relogio(p)} (já é um corte)"
        self._livre(s, "dividir")
        d = copy.deepcopy(s)
        d["id"] = uid()
        esq, total = p - self._ini(s), s["target_timerange"]["duration"]
        novos = []
        for ref in s["extra_material_refs"]:
            tipo, mat = self.material(ref)
            if mat:
                c = copy.deepcopy(mat)
                c["id"] = uid()
                self.m[tipo].append(c)
                novos.append(c["id"])
            if tipo == "material_animations":
                self.avisos.append("o trecho dividido tinha animação; confere as duas metades")
        d["extra_material_refs"] = novos
        # a transição fica no fim do trecho, ou seja, só na metade da direita
        s["extra_material_refs"] = [r for r in s["extra_material_refs"] if self.material(r)[0] != "transitions"]
        s["target_timerange"]["duration"] = esq
        d["target_timerange"] = {"start": p, "duration": total - esq}
        if s.get("source_timerange"):
            f = s["source_timerange"]["start"]
            s["source_timerange"]["duration"] = esq
            d["source_timerange"] = {"start": f + esq, "duration": total - esq}
        self.principal["segments"].append(d)
        return f"dividi em {relogio(p)}"

    def op_cortar(self, de, ate):
        """Tira da linha do tempo tudo entre `de` e `ate` e fecha o buraco."""
        a, b = self.q(de), min(self.q(ate), self.fim)
        if b <= a:
            raise Erro("cortar: o fim precisa vir depois do começo")
        self.op_dividir(em=a / MI)
        self.op_dividir(em=b / MI)
        self._fechar_espaco(a, b)
        return f"cortei de {relogio(a)} a {relogio(b)} ({(b - a) / MI:.2f} s)"

    def op_aparar(self, trecho, entrada=None, saida=None):
        """Muda o ponto de entrada e/ou saída de um trecho, em tempo do bruto."""
        s = self.trecho(trecho)
        self._livre(s, "aparar")
        f = s["source_timerange"]
        f0, f1 = f["start"], f["start"] + f["duration"]
        n0 = self.q(entrada) if entrada is not None else f0
        n1 = self.q(saida) if saida is not None else f1
        _, mat = self.material(s["material_id"])
        if n1 <= n0 or n0 < 0 or (mat.get("type") != "photo" and n1 > mat["duration"] + self.frame(1)):
            raise Erro("aparar: entrada e saída fora do arquivo")
        ini, fim = self._ini(s), self._fim(s)
        if n0 >= f1 or n1 <= f0:                           # outro pedaço do bruto: só a duração importa
            cabeca, cauda = 0, (n1 - n0) - (f1 - f0)
        else:
            cabeca, cauda = f0 - n0, n1 - f1               # positivo cresce, negativo encolhe
        if cauda > 0:
            self._abrir_espaco(fim, cauda)
        elif cauda < 0:
            self._fechar_espaco(fim + cauda, fim)
        if cabeca > 0:
            self._abrir_espaco(ini, cabeca)
        elif cabeca < 0:
            self._fechar_espaco(ini, ini - cabeca)
        s["source_timerange"] = {"start": n0, "duration": n1 - n0}
        s["target_timerange"] = {"start": ini, "duration": n1 - n0}
        return f"aparei o trecho em {relogio(ini)}: agora {(n1 - n0) / MI:.2f} s"

    def op_mover(self, trecho, para):
        """Muda a ordem: leva o trecho pra posição `para`. Não mexe nos outros trilhos."""
        segs = list(self.trechos)
        s = self.trecho(trecho)
        segs.remove(s)
        segs.insert(max(0, min(len(segs), int(para) - 1)), s)
        t = 0
        for x in segs:
            x["target_timerange"]["start"] = t
            t += x["target_timerange"]["duration"]
        if any(t["segments"] for t in self.trilhos if t is not self.principal):
            self.avisos.append("mudei a ordem dos trechos; textos e sons ficaram onde estavam, refaz a legenda se precisar")
        return f"movi o trecho pra posição {para}"

    def op_zoom(self, trecho, escala, x=None, y=None):
        """Escala do trecho (1.0 = 100%). x e y vão de -1 a 1."""
        s = self.trecho(trecho)
        if s.get("common_keyframes"):
            raise Erro("esse trecho tem keyframe; não vou mudar o zoom pra não estragar a animação")
        s["clip"]["scale"] = {"x": float(escala), "y": float(escala)}
        for eixo, v in (("x", x), ("y", y)):
            if v is not None:
                s["clip"]["transform"][eixo] = float(v)
        return f"zoom de {float(escala) * 100:.0f}% no trecho em {relogio(self._ini(s))}"

    def op_lut(self, arquivo, intensidade=1.0, trecho=None):
        """Aplica um LUT (.cube) num trecho, ou em todos da trilha principal. Não pega nos motions. Troca o LUT que já estiver lá."""
        p = Path(arquivo).expanduser().resolve()
        if not p.is_file() or p.suffix.lower() not in (".cube", ".3dl"):
            raise Erro(f"LUT não encontrado: {p}")
        alvo = [self.trecho(trecho)] if trecho is not None else self.trechos
        self.op_limpar_lut(trecho)
        for s in alvo:
            s["extra_material_refs"].append(self._lut(p, intensidade))
            s["enable_lut"] = True
        return f"LUT {p.name} a {float(intensidade) * 100:.0f}% em {len(alvo)} trecho(s)"

    def _lut(self, p, intensidade):
        i = uid()
        self.m["effects"].append({"id": i, "type": "lut", "name": p.name, "path": str(p), "value": float(intensidade), "version": "", "platform": "all",
                                  "category_id": "", "category_name": "", "resource_id": "", "effect_id": "", "formula_id": "", "request_id": "",
                                  "source_platform": 0, "apply_target_type": 0, "sub_type": "none", "adjust_params": [], "time_range": None})
        return i

    def op_camada_ajuste(self, lut, intensidade=1.0, de=0, ate=None, nome="Ajuste Claude"):
        """Camada de ajuste com LUT, logo acima da trilha principal e abaixo dos motions. Troca a anterior de mesmo nome."""
        p = Path(lut).expanduser().resolve()
        if not p.is_file() or p.suffix.lower() not in (".cube", ".3dl"):
            raise Erro(f"LUT não encontrado: {p}")
        a, b = self.q(de), self.q(ate) if ate is not None else self.fim
        if b <= a:
            raise Erro("camada de ajuste: o fim precisa vir depois do começo")
        self._limpar("adjust", nome)
        m = uid()
        self.m["placeholders"].append({"id": m, "type": "adjust", "name": nome})
        s = self._segmento(m, a, b - a, None, [self._lut(p, intensidade)], 11000, clip=False)
        s.update(enable_adjust=True, enable_lut=True, hdr_settings=None)
        t = self._trilho_novo("adjust", nome)
        t["segments"].append(s)
        self.principal
        self.trilhos.insert(next(i for i, x in enumerate(self.trilhos) if x is self.principal) + 1, t)
        return f"camada de ajuste com {p.name} a {float(intensidade) * 100:.0f}%"

    def op_limpar_lut(self, trecho=None):
        """Tira o LUT de um trecho, ou de todos."""
        n = 0
        for s in [self.trecho(trecho)] if trecho is not None else self.trechos:
            fica = [r for r in s["extra_material_refs"] if (self.material(r)[1] or {}).get("type") != "lut"]
            n += len(s["extra_material_refs"]) - len(fica)
            s["extra_material_refs"] = fica
        return f"tirei {n} LUT(s)"

    def op_volume(self, trecho=None, db=0.0, mudo=False):
        """Volume em dB de um trecho (ou de todos, sem `trecho`)."""
        v = 0.0 if mudo else min(10.0, 10 ** (float(db) / 20))
        alvo = [self.trecho(trecho)] if trecho is not None else self.trechos
        for s in alvo:
            s["volume"] = v
            if v:
                s["last_nonzero_volume"] = v
        return f"volume {'mudo' if mudo else f'{db:+} dB'} em {len(alvo)} trecho(s)"

    def op_camada(self, arquivo, de, entrada=0, saida=None, nome="Motion Claude", zoom=1.0, x=0.0, y=0.0, volume_db=None):
        """Põe um vídeo ou imagem por cima do principal (motion, b-roll), no tempo `de`. Sem volume_db fica mudo."""
        info = sondar(arquivo)
        if not info["video"]:
            raise Erro(f"{info['nome']} não tem imagem")
        if info["foto"] and saida is None:
            saida = segundos(entrada) + 3
        a, f0 = self.q(de), self.nframes(segundos(entrada) * MI)
        f1 = self.nframes(segundos(saida) * MI) if saida is not None else math.floor(info["dur"] * self.fps + 0.01)
        if f1 <= f0:
            raise Erro(f"{info['nome']}: saída antes da entrada")
        self.principal                                     # a camada nunca pode virar a trilha principal
        t = self._trilho_livre("video", nome, a, a + self.frame(f1) - self.frame(f0))
        t["flag"] = 2
        camadas = [x for x in self.trilhos if x["type"] == "video"]
        v = 0.0 if volume_db is None else 10 ** (volume_db / 20)
        s = self._segmento(self._midia(info), a, self.frame(f1) - self.frame(f0), self.frame(f0), [self._velocidade()], camadas.index(t), v, zoom, x, y)
        t["segments"].append(s)
        return f"camada {info['nome']} em {relogio(a)} ({(f1 - f0) / self.fps:.2f} s)"

    def op_limpar_camadas(self, nome="Motion Claude"):
        """Tira as camadas postas por aqui com esse nome."""
        return f"tirei {self._limpar('video', nome)} camada(s)"

    def op_som(self, arquivo, de, entrada=0, saida=None, volume_db=0.0, nome="Efeitos Claude"):
        """Efeito sonoro no tempo `de`."""
        info = sondar(arquivo)
        if not info["audio"]:
            raise Erro(f"{info['nome']} não tem áudio")
        a, f0 = self.q(de), self.q(entrada)
        dur = (self.q(saida) if saida is not None else math.floor(info["dur"] * MI)) - f0
        if dur <= 0:
            raise Erro(f"{info['nome']}: saída antes da entrada")
        i = next((x["id"] for x in self.m["audios"] if self.caminho(x) == info["path"] and x["type"] == "sound"), None)
        if i is None:
            i = uid()
            self.m["audios"].append({"id": i, "type": "sound", "path": info["path"], "name": info["nome"], "duration": math.floor(info["dur"] * MI),
                                     "category_id": "", "category_name": "local", "check_flag": 1, "wave_points": [], "music_id": str(uuid.uuid4())})
        t = self._trilho_livre("audio", nome, a, a + dur)
        t["segments"].append(self._segmento(i, a, dur, f0, [self._velocidade()], 0, min(10.0, 10 ** (volume_db / 20)), clip=False))
        return f"som {info['nome']} em {relogio(a)}"

    def op_limpar_sons(self, nome="Efeitos Claude"):
        """Tira os efeitos sonoros postos por aqui."""
        return f"tirei {self._limpar('audio', nome)} som(ns)"

    def op_legenda(self, texto, de, ate, y=None):
        """Uma legenda avulsa, no estilo de estilo.json. y vai de -1 (embaixo) a 1 (em cima)."""
        e = json.loads((AQUI / "estilo.json").read_text())
        fonte = str(Path(e["fonte"]).expanduser())
        if not Path(fonte).exists():
            raise Erro(f"fonte da legenda não encontrada: {fonte}")
        a, b = self.q(de), self.q(ate)
        if b <= a:
            raise Erro(f"legenda {texto!r}: o fim precisa vir depois do começo")
        # o CapCut conta o intervalo do estilo em unidades UTF-16 (emoji vale 2)
        tam = len(texto.encode("utf-16-le")) // 2
        i = uid()
        estilo = {"range": [0, tam], "size": e["tamanho"], "bold": False, "italic": False, "underline": False,
                  "font": {"id": "", "path": fonte},
                  "fill": {"alpha": 1.0, "content": {"render_type": "solid", "solid": {"alpha": 1.0, "color": e["cor"]}}}}
        if e.get("contorno"):
            estilo["strokes"] = [{"width": e["contorno"], "content": {"solid": {"alpha": 1.0, "color": e["cor_contorno"]}}}]
        self.m["texts"].append({
            "id": i, "type": "text", "alignment": 1, "typesetting": 0, "check_flag": 7, "global_alpha": 1.0, "letter_spacing": 0.0,
            "line_spacing": 0.02, "line_feed": 1, "line_max_width": e["largura_max"], "force_apply_line_max_width": False,
            "font_path": fonte, "font_size": e["tamanho"], "content": json.dumps({"text": texto, "styles": [estilo]}, ensure_ascii=False)})
        t = self._trilho("text", LEGENDAS)
        t["segments"].append(self._segmento(i, a, b - a, None, (), 14000 + len(t["segments"]), 1.0, 1.0, 0.0, e["y"] if y is None else float(y)))
        return f"legenda {texto!r} de {relogio(a)} a {relogio(b)}"

    def op_limpar_legendas(self):
        """Tira só as legendas feitas por aqui; texto posto à mão fica."""
        n = sum(len(t["segments"]) for t in self.trilhos if t["type"] == "text" and t.get("name") == LEGENDAS)
        self.d["tracks"] = [t for t in self.trilhos if not (t["type"] == "text" and t.get("name") == LEGENDAS)]
        return f"tirei {n} legenda(s) minhas"

    def op_legendar(self, max_palavras=4, max_letras=26, alturas=(), trocas=None):
        """Ouve o áudio já cortado e refaz as legendas a partir da fala.
        alturas: lista de [de, ate, y] pra mudar a altura em parte do vídeo. trocas: {"errado": "certo"} só deste vídeo (espaço duro no certo mantém as palavras juntas)."""
        palavras = self.ouvir()["palavras"]
        for errado, certo in (trocas or {}).items():
            palavras = trocar(palavras, errado.split(), certo.split(" "))
        if not palavras:
            raise Erro("não achei fala no vídeo pra legendar")
        limpas = self.op_limpar_legendas()
        blocos = agrupar(palavras, int(max_palavras), int(max_letras))
        um = 1 / self.fps
        feitas = 0
        ultimo = 0.0
        for n, (txt, a, b) in enumerate(blocos):
            prox = blocos[n + 1][1] if n + 1 < len(blocos) else self.fim / MI
            a = max(a, ultimo)
            b = prox if prox - b < 0.35 else b + 0.1       # pausa curta: emenda na próxima, sem piscar
            b = min(max(min(b, prox), a + 2 * um), self.fim / MI)
            if self.nframes(b * MI) <= self.nframes(a * MI):
                self.avisos.append(f"legenda sem espaço, ficou de fora: {txt!r}")
                continue
            # legenda que invade a troca de altura por pouco termina (ou começa) na troca
            for troca in sorted({segundos(v) for faixa in alturas for v in faixa[:2]}):
                if a < troca < b:
                    if b - troca <= 0.4 and troca - a >= 2 * um:
                        b = troca
                    elif troca - a <= 0.4:
                        a = troca
            meio = (a + b) / 2
            y = next((float(h) for i, f, h in alturas if segundos(i) <= meio < segundos(f)), None)
            self.op_legenda(txt, a, b, y)
            ultimo, feitas = b, feitas + 1
        return f"{feitas} legendas a partir da fala ({limpas})"

    def op_trilha(self, arquivo, entrada=0, de=0, ate=None, volume_db=None, abaixo_da_voz=15, fade_in=0.0, fade_out=1.0):
        """Música de fundo. Sem volume_db, calcula pra ficar `abaixo_da_voz` LU abaixo da fala."""
        info = sondar(arquivo)
        if not info["audio"]:
            raise Erro(f"{info['nome']} não tem áudio")
        a, b = self.q(de), self.q(ate) if ate is not None else self.fim
        dur = min(b - a, self.frame(math.floor((info["dur"] - segundos(entrada)) * self.fps)))
        if dur <= 0:
            raise Erro("trilha: não sobrou duração (o vídeo está vazio ou a entrada passa do fim da música)")
        if dur < b - a:
            self.avisos.append(f"a música acaba {(b - a - dur) / MI:.1f} s antes do fim do vídeo")
        if volume_db is None:
            with tempfile.TemporaryDirectory() as tmp:
                voz = lufs(self.audio_cortado(Path(tmp) / "voz.wav"))
            mus = lufs(info["path"], segundos(entrada), dur / MI)
            if voz is None or mus is None:
                raise Erro("não consegui medir voz e música pra calcular o volume; passa volume_db")
            volume_db = voz - float(abaixo_da_voz) - mus
            conta = f" (voz {voz:.1f} LUFS, música {mus:.1f} LUFS)"
        else:
            conta = ""
        self.d["tracks"] = [t for t in self.trilhos if not (t["type"] == "audio" and t.get("name") == TRILHA)]
        i, f = uid(), uid()
        self.m["audios"].append({"id": i, "type": "extract_music", "path": info["path"], "name": info["nome"], "duration": math.floor(info["dur"] * MI),
                                 "category_id": "", "category_name": "local", "check_flag": 1, "wave_points": [], "music_id": str(uuid.uuid4())})
        self.m["audio_fades"].append({"id": f, "type": "audio_fade", "fade_type": 0, "fade_in_duration": round(fade_in * MI), "fade_out_duration": round(fade_out * MI)})
        s = self._segmento(i, a, dur, self.q(entrada), [self._velocidade(), f], 0, min(10.0, 10 ** (volume_db / 20)), clip=False)
        self._trilho("audio", TRILHA)["segments"].append(s)
        return f"trilha {info['nome']} a {volume_db:+.1f} dB{conta}"

    def _ajustar_trilha(self):
        """A trilha posta por aqui nunca passa do fim do vídeo."""
        for t in self.trilhos:
            if t["type"] == "audio" and t.get("name") == TRILHA:
                t["segments"] = [s for s in t["segments"] if self._ini(s) < self.fim]
                for s in t["segments"]:
                    if self._fim(s) > self.fim:
                        s["target_timerange"]["duration"] = s["source_timerange"]["duration"] = self.fim - self._ini(s)
                if t["segments"] and max(map(self._fim, t["segments"])) < self.fim - self.frame(1):
                    self.avisos.append("a trilha acaba antes do fim do vídeo; refaz a operação trilha se quiser esticar")

    # ---------- som ----------
    def audio_cortado(self, destino):
        """Renderiza só o áudio da trilha principal, como ficou depois dos cortes."""
        entradas, filtros, t = [], [], 0
        for s in self.trechos:
            tipo, mat = self.material(s["material_id"])
            partes = [(None, self._ini(s) - t)] if self._ini(s) > t + self.frame(1) else []
            partes.append((s if mat and mat.get("has_audio") and s.get("volume", 1) > 0 else None, s["target_timerange"]["duration"]))
            for seg, dur in partes:
                n, dseg = len(filtros), dur / MI
                if seg is None:
                    entradas += ["-f", "lavfi", "-t", f"{dseg:.6f}", "-i", "anullsrc=r=48000:cl=mono"]
                    filtros.append(f"[{n}:a]anull[a{n}]")
                else:
                    vel, f = seg.get("speed", 1) or 1, seg["source_timerange"]
                    if not 0.5 <= vel <= 2:
                        raise Erro("trecho com velocidade fora de 0,5x a 2x; não consigo ouvir o áudio")
                    entradas += ["-ss", f"{f['start'] / MI:.6f}", "-t", f"{f['duration'] / MI:.6f}", "-i", self.caminho(mat)]
                    tempo = f"atempo={vel}," if vel != 1 else ""
                    filtros.append(f"[{n}:a:0]aresample=48000,aformat=channel_layouts=mono,{tempo}volume={seg.get('volume', 1)},apad,atrim=0:{dseg:.6f},asetpts=PTS-STARTPTS[a{n}]")
            t = self._fim(s)
        if not filtros:
            raise Erro("o projeto está vazio")
        junta = ";".join(filtros) + ";" + "".join(f"[a{i}]" for i in range(len(filtros))) + f"concat=n={len(filtros)}:v=0:a=1[o]"
        rodar([FFMPEG, "-v", "error", "-y", *entradas, "-filter_complex", junta, "-map", "[o]", destino])
        return destino

    def ouvir(self):
        """Transcreve o vídeo como está cortado. Serve pra legendar e pra conferir se algum corte comeu palavra."""
        with tempfile.TemporaryDirectory() as tmp:
            return transcrever(self.audio_cortado(Path(tmp) / "corte.wav"))


def fala(*args):
    if not VENV.exists():
        raise Erro("falta o ambiente de transcrição (.venv); ver README")
    r = rodar([VENV, AQUI / "fala.py", *args])
    return json.loads(r.stdout.strip().splitlines()[-1])


transcrever = lambda arq: fala("transcrever", arq)


# palavras que não seguram o fim de uma legenda: puxam pra próxima
FRACAS = set("a o as os um uma e é de do da dos das em no na nos nas que com pra para por se meu minha seu sua teu tua ao à mas ou como muito essa esse".split())


def agrupar(palavras, max_palavras, max_letras):
    """Junta palavras em legendas curtas: quebra em pausa e fim de frase, e não deixa artigo ou preposição sobrando no fim."""
    blocos, i = [], 0
    fim_de_frase = lambda t: t.rstrip("”\"’)")[-1:] in tuple(".?!…")
    junta = lambda g: " ".join(p["t"] for p in g)
    while i < len(palavras):
        j, natural = i + 1, False
        while j < len(palavras):
            ant, prox = palavras[j - 1], palavras[j]
            if (fim_de_frase(ant["t"]) or (ant["t"][-1] in ",;:" and j - i > 1) or prox["a"] - ant["b"] > 0.4 or prox["t"][0] in "“\""):
                natural = True
                break
            # uma palavra a mais passa quando fecha a frase, pra não sobrar sozinha na tela
            folga = 1 if fim_de_frase(prox["t"]) else 0
            if j - i >= max_palavras + folga or len(junta(palavras[i:j + 1])) > max_letras + 6 * folga:
                break
            j += 1
        if not natural and j < len(palavras):
            while j - i > 1 and re.sub(r"[^\w]", "", palavras[j - 1]["t"]).lower() in FRACAS:
                j -= 1
        blocos.append((junta(palavras[i:j]), palavras[i]["a"], palavras[j - 1]["b"]))
        i = j
    return blocos


def trocar(palavras, errado, certo):
    """Troca uma sequência de palavras por outra, repartindo o tempo. Ignora maiúscula e pontuação, e guarda a pontuação final."""
    limpa = lambda t: re.sub(r"[^\w]", "", t).lower()
    alvo, saida, i = [limpa(t) for t in errado], [], 0
    while i < len(palavras):
        grupo = palavras[i:i + len(alvo)]
        if [limpa(p["t"]) for p in grupo] != alvo:
            saida.append(palavras[i])
            i += 1
            continue
        a, b = grupo[0]["a"], grupo[-1]["b"]
        cada = (b - a) / len(certo)
        novas = [{"t": t, "a": round(a + n * cada, 3), "b": round(a + (n + 1) * cada, 3)} for n, t in enumerate(certo)]
        if novas[-1]["t"][-1].isalnum():
            novas[-1]["t"] += re.search(r"[^\w]*$", grupo[-1]["t"]).group()
        saida += novas
        i += len(alvo)
    return saida


def listar():
    return sorted(p.parent.name for p in RAIZ.glob("*/draft_info.json") if not p.parent.name.startswith(".")) if RAIZ.is_dir() else []


OPS = {n[3:]: f for n, f in vars(Projeto).items() if n.startswith("op_")}


def aplicar(nome, plano, simular=False):
    """Roda uma lista de operações e grava tudo de uma vez (ou nada)."""
    if not isinstance(plano, list) or not plano:
        raise Erro("o plano precisa ser uma lista de operações")
    for passo in plano:
        passo = dict(passo)
        op = passo.pop("op", None)
        if op not in OPS:
            raise Erro(f"operação desconhecida: {op!r}. Existem: {', '.join(OPS)}")
        try:
            inspect.signature(OPS[op]).bind(None, **passo)
        except TypeError as e:
            raise Erro(f"{op}: {e}")
    p = Projeto(nome)
    if p.travado() and not simular:
        raise Erro(f"o projeto {nome} está aberto no CapCut; fecha ele (volta pra tela inicial) e tenta de novo")
    feito = []
    for n, passo in enumerate(plano, 1):
        passo = dict(passo)
        op = passo.pop("op")
        try:
            feito.append(OPS[op](p, **passo))
        except Erro as e:
            raise Erro(f"passo {n} ({op}): {e}")
    if simular:
        p._ajustar_trilha()
        p.validar()
        return {"simulado": True, "feito": feito, "avisos": p.avisos, "duracao": round(p.fim / MI, 3)}
    guardado = p.salvar()
    return {"feito": feito, "avisos": p.avisos, "duracao": round(p.fim / MI, 3), "backup": guardado}


def novo(nome, formato="9:16", fps=30):
    if not nome or "/" in nome or nome.startswith("."):
        raise Erro(f"nome de projeto inválido: {nome!r}")
    if formato not in FORMATOS:
        raise Erro(f"formato {formato!r} não existe; usa {', '.join(FORMATOS)}")
    destino = RAIZ / nome
    if destino.exists():
        raise Erro(f"já existe um projeto chamado {nome}")
    d = json.loads((BASE / "draft_info.json").read_text())
    d.update(id=uid(), fps=float(fps))
    d["canvas_config"].update(width=FORMATOS[formato][0], height=FORMATOS[formato][1], ratio=formato)
    _criar(destino, BASE, nome, d)
    return f"projeto {nome} criado ({formato}, {fps} fps)"


def copiar(nome, outro):
    """Duplica um projeto, pra testar sem encostar no original."""
    p = Projeto(nome)
    if not outro or "/" in outro or outro.startswith("."):
        raise Erro(f"nome de projeto inválido: {outro!r}")
    destino = RAIZ / outro
    if destino.exists():
        raise Erro(f"já existe um projeto chamado {outro}")
    texto = json.dumps(p.d, ensure_ascii=False)
    velho, novo_ = (json.dumps(str(x), ensure_ascii=False)[1:-1] + "/" for x in (p.pasta, destino))
    d = json.loads(texto.replace(velho, novo_))
    d["id"] = uid()
    _criar(destino, p.pasta, outro, d)
    return f"copiei {nome} pra {outro}; o original não mudou"


def _criar(destino, origem, nome, d):
    # monta escondido e só depois põe o nome final, pro CapCut nunca ver um projeto pela metade
    tmp = destino.with_name(f".claude-{uid()[:8]}")
    try:
        shutil.copytree(origem, tmp, ignore=shutil.ignore_patterns(".locked", "*.claude-tmp"))
        dados = json.dumps(d, ensure_ascii=False, separators=(",", ":"))
        for f in ("draft_info.json", "template-2.tmp"):
            (tmp / f).write_text(dados)
        (tmp / "draft_info.json.bak").unlink(missing_ok=True)
        agora = time.time_ns() // 1000
        meta = json.loads((tmp / "draft_meta_info.json").read_text())
        meta.update(draft_id=uid(), draft_name=nome, draft_fold_path=str(destino), draft_root_path=str(RAIZ),
                    tm_draft_create=agora, tm_draft_modified=agora, tm_duration=d.get("duration", 0))
        (tmp / "draft_meta_info.json").write_text(json.dumps(meta, ensure_ascii=False, separators=(",", ":")))
        os.rename(tmp, destino)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise


def exportar(nome, saida):
    """Exporta o final pelo ffmpeg. Recusa se o projeto tem algo que só o CapCut sabe desenhar, e nunca sobrescreve."""
    destino = Path(saida).expanduser()
    if destino.suffix.lower() != ".mp4":
        raise Erro("a saída precisa terminar em .mp4")
    if destino.exists():
        raise Erro(f"já existe um arquivo em {destino}; escolhe outro nome")
    tela = Projeto(nome).d["canvas_config"]
    altura = round(1080 * tela["height"] / min(tela["width"], tela["height"]))
    tmp = destino.with_name(f".{destino.stem}.parcial.mp4")
    try:
        msg = rodar([VENV, AQUI / "previa.py", nome, tmp, altura, "final"]).stdout.strip()
        os.rename(tmp, destino)
    finally:
        tmp.unlink(missing_ok=True)
    return msg.replace(str(tmp), str(destino))


def backups(nome):
    pasta = BACKUPS / nome
    return sorted(p.name for p in pasta.iterdir()) if pasta.is_dir() else []


def restaurar(nome, qual=None):
    """Volta o projeto pra um backup (o último, se não disser qual). O estado atual também vira backup."""
    lista = backups(nome)
    if not lista:
        raise Erro(f"não tem backup de {nome}")
    qual = qual or lista[-1]
    if qual not in lista:
        raise Erro(f"backup {qual} não existe. Existem: {', '.join(lista)}")
    p = Projeto(nome)
    p.d = json.loads((BACKUPS / nome / qual / "draft_info.json").read_text())
    p.m = p.d["materials"]
    atual = p.salvar()
    return f"{nome} voltou pro backup {qual}; o estado de antes ficou em {atual}"


def estado():
    v = subprocess.run(["plutil", "-extract", "CFBundleShortVersionString", "raw", "/Applications/CapCut.app/Contents/Info.plist"], capture_output=True, text=True).stdout.strip()
    projs = []
    for n in listar():
        try:
            p = Projeto(n)
            projs.append({"nome": n, "duracao": round(p.fim / MI, 2), "aberto": p.travado()})
        except Erro as e:
            projs.append({"nome": n, "problema": str(e)})
    return {"capcut": v, "validada": v.startswith(VERSAO_VALIDADA), "rodando": capcut_rodando(), "projetos": projs}


def ajuda_ops():
    return {n: {"faz": (f.__doc__ or "").strip(), "campos": str(inspect.signature(f)).replace("(self, ", "(").replace("(self)", "()")} for n, f in OPS.items()}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Edita projetos do CapCut por fora.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    def cmd(nome, ajuda, *args):
        s = sub.add_parser(nome, help=ajuda)
        for a, kw in args:
            s.add_argument(a, **kw)
    P = ("projeto", {})
    cmd("status", "versão do CapCut e projetos")
    cmd("operacoes", "lista as operações do plano")
    cmd("ver", "mostra a linha do tempo", P)
    cmd("novo", "cria um projeto vazio", P, ("--formato", {"default": "9:16"}), ("--fps", {"type": float, "default": 30}))
    cmd("copiar", "duplica um projeto", P, ("outro", {}))
    cmd("aplicar", "roda um plano JSON (arquivo ou - pra stdin)", P, ("plano", {}), ("--simular", {"action": "store_true"}))
    cmd("ouvir", "transcreve o vídeo como está cortado", P)
    cmd("transcrever", "transcreve um arquivo", ("arquivo", {}))
    cmd("falas", "acha os trechos de fala de um bruto", ("arquivo", {}), ("--pausa", {"default": "0.35"}))
    cmd("previa", "renderiza uma prévia do projeto em MP4, sem abrir o CapCut", P, ("saida", {}), ("--altura", {"type": int, "default": 960}))
    cmd("exportar", "exporta o final em 1080p e 15 Mbps, sem abrir o CapCut", P, ("saida", {}))
    cmd("backups", "lista os backups", P)
    cmd("restaurar", "volta pra um backup", P, ("qual", {"nargs": "?"}))
    a = ap.parse_args(argv)
    try:
        r = {"status": lambda: estado(), "operacoes": lambda: ajuda_ops(), "ver": lambda: Projeto(a.projeto).resumo(),
             "novo": lambda: novo(a.projeto, a.formato, a.fps), "copiar": lambda: copiar(a.projeto, a.outro),
             "aplicar": lambda: aplicar(a.projeto, json.loads(sys.stdin.read() if a.plano == "-" else Path(a.plano).read_text()), a.simular),
             "ouvir": lambda: Projeto(a.projeto).ouvir(), "transcrever": lambda: transcrever(sondar(a.arquivo)["path"]),
             "falas": lambda: fala("falas", sondar(a.arquivo)["path"], a.pausa),
             "previa": lambda: rodar([VENV, AQUI / "previa.py", a.projeto, a.saida, a.altura]).stdout.strip(),
             "exportar": lambda: exportar(a.projeto, a.saida),
             "backups": lambda: backups(a.projeto), "restaurar": lambda: restaurar(a.projeto, a.qual)}[a.cmd]()
    except (Erro, ValueError, OSError) as e:
        print(f"ERRO: {e}", file=sys.stderr)
        return 1
    print(r if isinstance(r, str) else json.dumps(r, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
