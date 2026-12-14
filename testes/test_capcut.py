"""Testes da API. Rodam numa pasta temporária: não encostam nos projetos do CapCut.
python3.12 -m unittest discover -s testes"""
import json, os, subprocess, sys, tempfile, unittest
from pathlib import Path

TMP = tempfile.TemporaryDirectory()
os.environ["CAPCUT_RAIZ"], os.environ["CAPCUT_BACKUPS"] = f"{TMP.name}/proj", f"{TMP.name}/bkp"
os.mkdir(f"{TMP.name}/proj")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import capcut as cc

M = Path(TMP.name) / "mídia teste"; M.mkdir()
def ff(*a): subprocess.run([cc.FFMPEG, "-v", "error", "-y", *map(str, a)], check=True)
for n, hz in (("a", 330), ("b", 440)):
    ff("-f", "lavfi", "-i", "color=c=blue:s=270x480:r=30:d=10", "-f", "lavfi", "-i", f"sine=frequency={hz}:duration=10", "-shortest", M / f"{n}.mp4")
ff("-f", "lavfi", "-i", "sine=frequency=110:duration=30", "-af", "volume=-6dB", M / "musica.mp3")
ff("-f", "lavfi", "-i", "color=c=red:s=270x480", "-frames:v", "1", M / "foto.png")
A, B, MUS = str(M / "a.mp4"), str(M / "b.mp4"), str(M / "musica.mp3")

class Base(unittest.TestCase):
    n = 0
    def setUp(self):
        Base.n += 1; self.p = f"T{Base.n}"; cc.novo(self.p)
        self.rodando = cc.capcut_rodando; cc.capcut_rodando = lambda: True
    def tearDown(self): cc.capcut_rodando = self.rodando
    def fazer(self, *ops): return cc.aplicar(self.p, list(ops))
    def itens(self, tipo="video", nome=None):
        return next((t["itens"] for t in cc.Projeto(self.p).resumo()["trilhos"] if t["tipo"] == tipo and (nome is None or t["nome"] == nome)), [])
    def tempos(self, *a): return [(i["ini"], i["fim"]) for i in self.itens(*a)]
    def tres(self):
        self.fazer(dict(op="inserir", arquivo=A, entrada=0, saida=4), dict(op="inserir", arquivo=B, entrada=1, saida=5), dict(op="inserir", arquivo=A, entrada=6, saida=8))
    def bruto(self): return (cc.RAIZ / self.p / "draft_info.json").read_bytes()

class Montagem(Base):
    def test_inserir(self):
        self.tres(); self.assertEqual(self.tempos(), [(0, 4), (4, 8), (8, 10)]); self.assertEqual(self.itens()[1]["bruto"], [1, 5])
    def test_inserir_no_meio_empurra_o_resto(self):
        self.tres(); self.fazer(dict(op="legenda", texto="x", de=5, ate=6), dict(op="inserir", arquivo=B, saida=2, posicao=2))
        self.assertEqual(self.tempos(), [(0, 4), (4, 6), (6, 10), (10, 12)]); self.assertEqual(self.tempos("text"), [(7, 8)])
    def test_arquivo_inteiro_nao_passa_do_fim(self):
        self.fazer(dict(op="inserir", arquivo=A)); self.assertAlmostEqual(self.itens()[0]["fim"], 10, delta=0.1)
    def test_foto(self):
        self.fazer(dict(op="inserir", arquivo=str(M / "foto.png"))); self.assertEqual(self.tempos(), [(0, 3)])
    def test_midia_repetida_nao_duplica(self):
        self.tres(); self.assertEqual(len(cc.Projeto(self.p).m["videos"]), 2)
    def test_saida_alem_do_arquivo(self):
        with self.assertRaises(cc.Erro): self.fazer(dict(op="inserir", arquivo=A, saida=50))
    def test_relogio(self):
        self.assertEqual(cc.segundos("1:02.5"), 62.5); self.assertEqual(cc.segundos("0:01:02,5"), 62.5)

class Corte(Base):
    def test_remover(self):
        self.tres(); self.fazer(dict(op="remover", trecho=2)); self.assertEqual(self.tempos(), [(0, 4), (4, 6)])
    def test_cortar_dentro_de_um_trecho(self):
        self.tres(); self.fazer(dict(op="cortar", de=1, ate=2))
        self.assertEqual(self.tempos(), [(0, 1), (1, 3), (3, 7), (7, 9)]); self.assertEqual([i["bruto"] for i in self.itens()][:2], [[0, 1], [2, 4]])
    def test_cortar_atravessando_trechos(self):
        self.tres(); self.fazer(dict(op="cortar", de=3, ate=9)); self.assertEqual(self.tempos(), [(0, 3), (3, 4)])
        self.assertEqual([i["bruto"] for i in self.itens()], [[0, 3], [7, 8]])
    def test_cortar_puxa_legendas(self):
        self.tres(); self.fazer(*[dict(op="legenda", texto=t, de=a, ate=b) for t, a, b in (("antes", 0, 1), ("atravessa", 1, 4), ("dentro", 4, 5), ("pega o fim", 5, 7), ("depois", 8, 9))])
        r = self.fazer(dict(op="cortar", de=3, ate=6))
        self.assertEqual([(i["texto"], i["ini"], i["fim"]) for i in self.itens("text")], [("antes", 0, 1), ("atravessa", 1, 3), ("pega o fim", 3, 4), ("depois", 5, 6)])
        self.assertTrue(any("dentro" in a for a in r["avisos"]))
    def test_dividir_nao_muda_duracao_e_separa_materiais(self):
        self.tres(); self.fazer(dict(op="dividir", em=2)); self.assertEqual(self.tempos(), [(0, 2), (2, 4), (4, 8), (8, 10)])
        s = cc.Projeto(self.p).trechos; self.assertFalse(set(s[0]["extra_material_refs"]) & set(s[1]["extra_material_refs"]))
    def test_aparar(self):
        for e, s, dur in ((1, 3, 2), (0, 8, 8), (2, None, 3), (None, 3, 2), (6, 9, 3), (0, 1, 1)):
            with self.subTest(e=e, s=s):
                self.setUp(); self.tres(); self.fazer(dict(op="legenda", texto="fim", de=9, ate=10), dict(op="aparar", trecho=2, **{k: v for k, v in (("entrada", e), ("saida", s)) if v is not None}))
                self.assertEqual(self.tempos(), [(0, 4), (4, 4 + dur), (4 + dur, 6 + dur)]); self.assertEqual(self.tempos("text"), [(5 + dur, 6 + dur)])
    def test_mover(self):
        self.tres(); self.fazer(dict(op="mover", trecho=3, para=1)); self.assertEqual(self.tempos(), [(0, 2), (2, 6), (6, 10)]); self.assertEqual(self.itens()[0]["bruto"], [6, 8])
    def test_keyframe_e_velocidade_recusam(self):
        self.tres(); p = cc.Projeto(self.p); p.trechos[0]["common_keyframes"] = [{}]; p.trechos[1]["speed"] = 2.0; p.salvar()
        for em in (2, 6):
            with self.assertRaises(cc.Erro): self.fazer(dict(op="dividir", em=em))
    def test_zoom_e_volume(self):
        self.tres(); self.fazer(dict(op="zoom", trecho=1, escala=1.2, y=.1), dict(op="volume", trecho=1, db=-6), dict(op="volume", trecho=2, mudo=True))
        i = self.itens(); self.assertEqual(i[0]["zoom"], 1.2); self.assertAlmostEqual(i[0]["volume"], .501, 3); self.assertEqual(i[1]["volume"], 0)

class Cor(Base):
    def test_lut_em_todos_troca_e_limpa(self):
        c = M / "x.cube"; c.write_text("LUT_3D_SIZE 2\n"); lut = lambda: [[m["value"] for r in s["extra_material_refs"] for m in [p.material(r)[1]] if m["type"] == "lut"] for s in p.trechos]
        self.tres(); self.fazer(dict(op="camada", arquivo=B, de=1, saida=1), dict(op="lut", arquivo=str(c))); p = cc.Projeto(self.p); self.assertEqual(lut(), [[1.0]] * 3)
        self.assertTrue(all((p.material(r)[1] or {}).get("type") != "lut" for t in p.trilhos if t is not p.principal for s in t["segments"] for r in s["extra_material_refs"]))
        self.fazer(dict(op="lut", arquivo=str(c), intensidade=.5, trecho=2)); p = cc.Projeto(self.p); self.assertEqual(lut(), [[1.0], [.5], [1.0]])
        self.fazer(dict(op="limpar_lut")); p = cc.Projeto(self.p); self.assertEqual(lut(), [[], [], []])
        with self.assertRaises(cc.Erro): self.fazer(dict(op="lut", arquivo=str(M / "nao.cube")))

class Ajuste(Base):
    def test_camada_fica_entre_o_principal_e_os_motions(self):
        c = M / "y.cube"; c.write_text("LUT_3D_SIZE 2\n"); self.tres()
        self.fazer(dict(op="camada", arquivo=B, de=1, saida=1), dict(op="camada_ajuste", lut=str(c), intensidade=.75)); self.fazer(dict(op="camada_ajuste", lut=str(c)))
        p = cc.Projeto(self.p); self.assertEqual([t["type"] for t in p.trilhos], ["video", "adjust", "video"]); s = p.trilhos[1]["segments"]; self.assertEqual(len(s), 1)
        self.assertEqual((p._ini(s[0]), p._fim(s[0])), (0, p.fim)); self.assertEqual(p.material(s[0]["material_id"])[0], "placeholders")

class Som(Base):
    def test_trilha_fica_15_abaixo_da_voz(self):
        self.tres(); self.fazer(dict(op="trilha", arquivo=MUS)); t = self.itens("audio")[0]; self.assertEqual((t["ini"], t["fim"]), (0, 10))
        p = cc.Projeto(self.p); voz = cc.lufs(p.audio_cortado(M / "v.wav")); import math
        self.assertAlmostEqual(cc.lufs(MUS, 0, 10) + 20 * math.log10(t["volume"]), voz - 15, delta=.2)
    def test_trilha_encolhe_com_o_video_e_nao_anda(self):
        self.tres(); self.fazer(dict(op="trilha", arquivo=MUS, volume_db=-20), dict(op="cortar", de=0, ate=3)); self.assertEqual(self.tempos("audio"), [(0, 7)])
        self.fazer(dict(op="inserir", arquivo=A, saida=1, posicao=1)); self.assertEqual(self.tempos("audio")[0][0], 0)
    def test_trilha_substitui(self):
        self.tres(); [self.fazer(dict(op="trilha", arquivo=MUS, volume_db=-20)) for _ in "12"]; self.assertEqual(len(self.itens("audio")), 1)
    def test_audio_cortado_tem_a_duracao_do_video(self):
        self.tres(); self.assertAlmostEqual(cc.sondar(cc.Projeto(self.p).audio_cortado(M / "c.wav"))["dur"], 10, delta=.02)

class Camada(Base):
    def test_camada_fica_por_cima_e_anda_com_o_corte(self):
        self.tres(); self.fazer(dict(op="camada", arquivo=B, de=5, saida=2)); p = cc.Projeto(self.p)
        self.assertEqual(len(p.trechos), 3); self.assertEqual(self.tempos("video", "Motion Claude"), [(5, 7)])
        self.fazer(dict(op="cortar", de=0, ate=1)); self.assertEqual(self.tempos("video", "Motion Claude"), [(4, 6)])
        self.fazer(dict(op="limpar_camadas")); self.assertEqual(self.itens("video", "Motion Claude"), [])
    def test_camada_em_projeto_vazio_nao_vira_principal(self):
        self.fazer(dict(op="camada", arquivo=B, de=0, saida=2)); self.assertEqual(cc.Projeto(self.p).trechos, [])

class Efeitos(Base):
    def test_sons_que_se_cruzam_vao_pra_outro_trilho(self):
        self.tres(); self.fazer(dict(op="som", arquivo=MUS, de=1, saida=2, volume_db=-13), dict(op="som", arquivo=MUS, de=2, saida=1), dict(op="som", arquivo=MUS, de=5, saida=1))
        self.assertEqual(self.tempos("audio", "Efeitos Claude"), [(1, 3), (5, 6)]); self.assertEqual(self.tempos("audio", "Efeitos Claude 2"), [(2, 3)])
        self.fazer(dict(op="limpar_sons")); self.assertEqual([t for t in cc.Projeto(self.p).trilhos if t["type"] == "audio"], [])

class Legenda(Base):
    def test_trocar(self):
        w = [dict(t=t, a=i, b=i + 1) for i, t in enumerate(("lojas", ".acmi", ".com", ".br", "do", "Acmi."))]
        r = cc.trocar(cc.trocar(w, ["lojas", "acmi", "com", "br"], ["lojas.acme.com.br"]), ["acmi"], ["Acme"])
        self.assertEqual([(x["t"], x["a"], x["b"]) for x in r], [("lojas.acme.com.br", 0, 4), ("do", 4, 5), ("Acme.", 5, 6)])
    def test_agrupar(self):
        w = [dict(t=t, a=a, b=a + .3) for t, a in (("Oi,", 0), ("eu", .4), ("sou", .7), ("o", 1), ("Brunno.", 1.3), ("Tudo", 1.7), ("bem?", 2.5))]
        self.assertEqual([b[0] for b in cc.agrupar(w, 4, 24)], ["Oi, eu sou o Brunno.", "Tudo", "bem?"])
    def test_agrupar_nao_sobra_palavra_fraca_nem_aspas(self):
        w = [dict(t=t, a=i * .3, b=i * .3 + .3) for i, t in enumerate("agora como foi o último mês do seu restaurante, posso perguntar “Como foi o desempenho nos últimos 30 dias?” A partir".split())]
        r = [b[0] for b in cc.agrupar(w, 4, 26)]
        self.assertEqual(r, ["agora como foi", "o último mês", "do seu restaurante,", "posso perguntar", "“Como foi o desempenho", "nos últimos 30 dias?”", "A partir"])
        self.assertEqual(" ".join(r), " ".join(p["t"] for p in w))
    def test_legendar_troca_so_as_minhas(self):
        self.tres(); p = cc.Projeto(self.p); t = p._trilho_novo("text"); p.op_legenda("à mão", 1, 2); seg = p._trilho("text", cc.LEGENDAS)["segments"].pop(); t["segments"].append(seg); p.trilhos.append(t); p.salvar()
        antigo = cc.Projeto.ouvir; cc.Projeto.ouvir = lambda s: {"palavras": [dict(t="olá", a=.5, b=.9), dict(t="mundo.", a=.9, b=1.4), dict(t="fim", a=9.9, b=10.4)]}
        try: self.fazer(dict(op="legendar")); self.fazer(dict(op="legendar"))
        finally: cc.Projeto.ouvir = antigo
        self.assertEqual([i["texto"] for i in self.itens("text", cc.LEGENDAS)], ["olá mundo.", "fim"]); self.assertEqual([i["texto"] for i in self.itens("text", "")], ["à mão"])
        self.assertLessEqual(self.itens("text", cc.LEGENDAS)[-1]["fim"], 10)
    def test_legenda_nao_invade_a_troca_de_altura(self):
        self.tres(); antigo = cc.Projeto.ouvir; cc.Projeto.ouvir = lambda s: {"palavras": [dict(t="na", a=3, b=3.5), dict(t="conversa.", a=3.5, b=4.1), dict(t="Você", a=4.9, b=5.6), dict(t="sabe.", a=5.6, b=6)]}
        try: self.fazer(dict(op="legendar", alturas=[[0, 4, -.5], [4, 5, .1], [5, 10, -.1]]))
        finally: cc.Projeto.ouvir = antigo
        self.assertEqual(self.tempos("text"), [(3, 4), (5, 6.1)])
    def test_emoji(self):
        self.tres(); self.fazer(dict(op="legenda", texto="oi 🚀", de=0, ate=1)); c = json.loads(cc.Projeto(self.p).m["texts"][0]["content"]); self.assertEqual(c["styles"][0]["range"], [0, 5])

class Protecao(Base):
    def test_projeto_aberto_nao_e_tocado(self):
        self.tres(); antes = self.bruto(); (cc.RAIZ / self.p / ".locked").touch()
        with self.assertRaisesRegex(cc.Erro, "aberto"): self.fazer(dict(op="remover", trecho=1))
        self.assertEqual(self.bruto(), antes)
    def test_trava_velha_com_capcut_fechado(self):
        self.tres(); (cc.RAIZ / self.p / ".locked").touch(); cc.capcut_rodando = lambda: False; self.fazer(dict(op="remover", trecho=1))
    def test_plano_com_erro_no_meio_nao_grava_nada(self):
        self.tres(); antes = self.bruto(); b = len(cc.backups(self.p))
        for ruim in (dict(op="remover", trecho=9), dict(op="xpto"), dict(op="zoom", trecho=1), dict(op="legenda", texto="a", de=2, ate=1)):
            with self.assertRaises(cc.Erro): self.fazer(dict(op="remover", trecho=1), ruim)
        self.assertEqual(self.bruto(), antes); self.assertEqual(len(cc.backups(self.p)), b)
    def test_mudou_por_baixo(self):
        self.tres(); p = cc.Projeto(self.p); self.fazer(dict(op="remover", trecho=1))
        with self.assertRaisesRegex(cc.Erro, "mudou"): p.salvar()
    def test_sobreposicao_e_barrada(self):
        self.tres()
        with self.assertRaisesRegex(cc.Erro, "sobrepõe"): self.fazer(dict(op="legenda", texto="a", de=1, ate=3), dict(op="legenda", texto="b", de=2, ate=4))
    def test_backup_e_restaurar(self):
        self.tres(); antes = self.bruto(); self.fazer(dict(op="remover", trecho=1)); cc.restaurar(self.p); self.assertEqual(json.loads(self.bruto()), json.loads(antes))
    def test_simular_nao_grava(self):
        self.tres(); antes = self.bruto(); r = cc.aplicar(self.p, [dict(op="remover", trecho=1)], simular=True); self.assertEqual(r["duracao"], 6); self.assertEqual(self.bruto(), antes)
    def test_copiar_nao_liga_com_o_original(self):
        local = cc.RAIZ / self.p / "Resources/x.mp4"; ff("-i", A, "-c", "copy", local); self.fazer(dict(op="inserir", arquivo=str(local), saida=2)); antes = self.bruto()
        cc.copiar(self.p, self.p + "-copia"); c = cc.Projeto(self.p + "-copia"); self.assertIn("-copia/", c.caminho(c.m["videos"][0])); cc.aplicar(c.nome, [dict(op="remover", trecho=1)]); self.assertEqual(self.bruto(), antes)
    def test_nao_sobrescreve_e_recusa_nome_ruim(self):
        for f in (lambda: cc.novo(self.p), lambda: cc.copiar(self.p, self.p), lambda: cc.novo("../x"), lambda: cc.Projeto("..")):
            with self.assertRaises(cc.Erro): f()
    def test_formato_desconhecido_e_recusado(self):
        (cc.RAIZ / self.p / "Timelines").mkdir()
        with self.assertRaises(cc.Erro): cc.Projeto(self.p)
        (cc.RAIZ / self.p / "Timelines").rmdir(); (cc.RAIZ / self.p / "draft_info.json").write_bytes(b"\x00\x99cifrado")
        with self.assertRaises(cc.Erro): cc.Projeto(self.p)

if __name__ == "__main__": unittest.main()
