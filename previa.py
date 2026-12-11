"""Renderiza o projeto em MP4 pelo ffmpeg, a partir do draft_info.json, sem abrir o CapCut.

Cobre o que a API sabe fazer: cortes, zoom e posição, camadas, LUT, camada de ajuste com LUT, legenda simples e som.
Efeito, transição, animação, máscara, velocidade e filtro do CapCut não: nesse caso o modo final recusa em vez de sair errado.

previa.py <projeto> <saida.mp4> [altura] [final]   (roda no .venv; quem chama é o capcut.py)
"""
import json, subprocess, sys, tempfile
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
import capcut as cc

S = lambda us: us / cc.MI
# medido no export do CapCut 9.9.0: tamanho 12 = 57,6 px em 1080 de largura
PX_POR_TAMANHO, CONTORNO = 4.80, 56.0
YUV = "scale=out_color_matrix=bt709:out_range=tv"


def fora_do_alcance(p):
    """O que existe no projeto e este renderizador não sabe desenhar."""
    ruim = []
    for t in p.trilhos:
        if t["type"] not in ("video", "audio", "text", "adjust"):
            ruim.append(f"trilho de {t['type']}")
        for s in t["segments"]:
            onde = f"{t['type']} em {cc.relogio(p._ini(s))}"
            if not s.get("visible", True):
                ruim.append(f"{onde}: item escondido")
            if s.get("common_keyframes"):
                ruim.append(f"{onde}: keyframe")
            if s.get("speed", 1) != 1 or s.get("reverse"):
                ruim.append(f"{onde}: velocidade ou reverso")
            c = s.get("clip") or {}
            if c.get("rotation") or c.get("alpha", 1) != 1 or any((c.get("flip") or {}).values()) or (c.get("scale") or {}).get("x") != (c.get("scale") or {}).get("y"):
                ruim.append(f"{onde}: rotação, opacidade, espelho ou escala desigual")
            for r in s["extra_material_refs"]:
                tipo, m = p.material(r)
                if tipo in ("transitions", "common_mask", "chromas", "hsl", "video_effects", "material_animations", "audio_effects") or (tipo == "effects" and m.get("type") != "lut"):
                    ruim.append(f"{onde}: {tipo} {m.get('name') or m.get('type') or ''}".strip())
        if t.get("attribute"):
            ruim.append(f"trilho de {t['type']} mudo, oculto ou travado")
    return sorted(set(ruim))


def legendas(p, larg, alt, tmp):
    """Todas as legendas num vídeo só, transparente. Desenha em 4x e reduz, pra borda ficar lisa."""
    itens = []
    for t in p.trilhos:
        for s in t["segments"] if t["type"] == "text" else []:
            _, m = p.material(s["material_id"])
            e = json.loads(m["content"])
            itens.append((p.nframes(p._ini(s)), p.nframes(p._fim(s)), e["text"], e["styles"][0], s["clip"]["transform"], s["clip"]["scale"]["x"]))
    if not itens:
        return None
    Z = 4
    cor = lambda e: tuple(round(v * 255) for v in e["content"]["solid"]["color"])
    def quadro(n, texto=None, e=None, pos=None, zoom=1):
        im = Image.new("RGBA", (larg, alt))
        if texto:
            px = e["size"] * PX_POR_TAMANHO * zoom * larg / 1080
            caminho = (e.get("font") or {}).get("path") or ""
            fonte = ImageFont.truetype(caminho if Path(caminho).exists() else "/System/Library/Fonts/Helvetica.ttc", round(px * Z))
            borda = (e.get("strokes") or [None])[0]
            b = round(borda["width"] * CONTORNO * px / 57 * Z) if borda else 0
            faixa = Image.new("RGBA", (larg * Z, round(px * 3) * Z))
            d = ImageDraw.Draw(faixa)
            xy = (faixa.width / 2, faixa.height / 2)
            if b:
                d.text(xy, texto, font=fonte, fill=cor(borda), anchor="mm", stroke_width=b, stroke_fill=cor(borda))
            d.text(xy, texto, font=fonte, fill=cor(e["fill"]), anchor="mm")
            faixa = faixa.resize((larg, round(px * 3)), Image.LANCZOS)
            im.paste(faixa, (round(larg / 2 * pos["x"]), round(alt / 2 * (1 - pos["y"]) - faixa.height / 2)))
        f = tmp / f"leg{n:04d}.png"
        im.save(f)
        return f
    linhas, agora, vazio = [], 0, quadro(0)
    for n, (a, b, *resto) in enumerate(sorted(itens, key=lambda i: i[0]), 1):
        if a > agora:
            linhas.append((vazio, a - agora))
        linhas.append((quadro(n, *resto), b - max(a, agora)))
        agora = b
    lista = tmp / "legendas.txt"
    lista.write_text("".join(f"file '{f}'\nduration {d / p.fps:.6f}\n" for f, d in linhas if d > 0) + f"file '{vazio}'\n")
    return lista


def renderizar(nome, saida, alt=960, final=False):
    p = cc.Projeto(nome)
    ruim = fora_do_alcance(p)
    if ruim and final:
        raise cc.Erro("não dá pra exportar por aqui sem perder coisa, exporta pelo CapCut. O projeto tem:\n- " + "\n- ".join(ruim))
    W, H = p.d["canvas_config"]["width"], p.d["canvas_config"]["height"]
    k = alt / H
    larg, alt = round(W * k / 2) * 2, round(alt / 2) * 2
    lut_de = lambda s: next((e for e in (p.material(r)[1] or {} for r in s["extra_material_refs"]) if e.get("type") == "lut"), None) if s.get("enable_lut", True) else None
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        ent, fil, n = ["-f", "lavfi", "-i", f"color=c=black:s={larg}x{alt}:r={p.fps}:d={S(p.fim):.4f}"], [], 1
        fil.append(f"[0:v]{YUV},format=yuv444p10le[base]")
        base = "base"
        def grade(efeito, rot):
            """Filtro de LUT com a intensidade do CapCut."""
            cubo = tmp / f"{rot}.cube"                       # nome curto: colchete e espaço atrapalham o filtro
            cubo.symlink_to(p.caminho(efeito))
            v = float(efeito.get("value", 1))
            if v >= 0.999:
                return f"lut3d={cubo}:interp=tetrahedral"
            return f"split[{rot}a][{rot}b];[{rot}b]lut3d={cubo}:interp=tetrahedral[{rot}c];[{rot}a][{rot}c]blend=all_mode=normal:all_opacity={1 - v:.4f}"
        for trilho in [p.principal] + [x for x in p.trilhos if x["type"] == "video" and x is not p.principal]:
            for s in sorted(trilho["segments"], key=p._ini):
                _, m = p.material(s["material_id"])
                c, f, ini, dur = s["clip"], s["source_timerange"], S(p._ini(s)), S(s["target_timerange"]["duration"])
                enc = min(W / m["width"], H / m["height"]) * k * c["scale"]["x"]
                w, h = max(2, round(m["width"] * enc / 2) * 2), max(2, round(m["height"] * enc / 2) * 2)
                x = round(larg / 2 * (1 + c["transform"]["x"]) - w / 2)
                y = round(alt / 2 * (1 - c["transform"]["y"]) - h / 2)
                foto = m["type"] == "photo"
                sobra = 0 if foto else min(3, p.nframes(f["start"]))
                ent += (["-loop", "1", "-t", f"{dur:.4f}"] if foto else ["-ss", f"{max(0, S(f['start']) - sobra / p.fps):.6f}", "-t", f"{dur + 0.3:.4f}"]) + ["-i", p.caminho(m)]
                # recorta o que cai fora da tela antes da cor, pra não gastar à toa
                x0, y0, x1, y1 = max(0, -x), max(0, -y), min(w, larg - x), min(h, alt - y)
                corta = f",crop={x1 - x0}:{y1 - y0}:{x0}:{y0}" if (x1 - x0, y1 - y0) != (w, h) else ""
                e = lut_de(s)
                pix = "yuva444p10le" if not e else "yuv444p10le"
                cor = f",format=gbrp16le,{grade(e, f'l{n}')}" if e else ""
                fil.append(f"[{n}:v]fps={p.fps}:round=up:start_time=0,trim=start_frame={sobra},scale={w}:{h}:flags=lanczos{corta}{cor},{YUV},format={pix},setpts=PTS-STARTPTS+{ini:.6f}/TB[v{n}]")
                fil.append(f"[{base}][v{n}]overlay={max(0, x)}:{max(0, y)}:format=yuv444p10:eof_action=repeat:enable='gte(t,{ini - 0.001:.4f})*lt(t,{ini + dur - 0.001:.4f})'[b{n}]")
                base, n = f"b{n}", n + 1
            if trilho is p.principal:                        # camada de ajuste fica entre o principal e os motions
                for s in [s for x in p.trilhos if x["type"] == "adjust" for s in x["segments"]]:
                    e = lut_de(s)
                    if e:
                        r = f"aj{len(fil)}"
                        a, b = S(p._ini(s)), S(p._fim(s))
                        fil.append(f"[{base}]split[{r}0][{r}1];[{r}1]format=gbrp16le,{grade(e, r)},{YUV},format=yuv444p10le[{r}2];[{r}0][{r}2]overlay=format=yuv444p10:enable='gte(t,{a - 0.001:.4f})*lt(t,{b - 0.001:.4f})'[{r}]")
                        base = r
        leg = legendas(p, larg, alt, tmp)
        if leg:
            ent += ["-f", "concat", "-safe", "0", "-i", leg]
            fil.append(f"[{n}:v]fps={p.fps},{YUV},format=yuva444p10le[leg];[{base}][leg]overlay=0:0:format=yuv444p10:eof_action=pass[blg]")
            base, n = "blg", n + 1
        ent += ["-i", p.audio_cortado(tmp / "voz.wav")]
        sons, n = [f"[{n}:a]aformat=channel_layouts=stereo[s{n}]"], n + 1
        for trilho in p.trilhos:
            for s in trilho["segments"] if trilho["type"] == "audio" else []:
                _, m = p.material(s["material_id"])
                f, ini, dur = s["source_timerange"], S(p._ini(s)), S(s["target_timerange"]["duration"])
                ent += ["-ss", f"{S(f['start']):.4f}", "-t", f"{dur:.4f}", "-i", p.caminho(m)]
                fade = next((x for x in p.m["audio_fades"] if x["id"] in s["extra_material_refs"]), None)
                fa = ""
                if fade and fade["fade_in_duration"]:
                    fa += f",afade=in:d={S(fade['fade_in_duration'])}"
                if fade and fade["fade_out_duration"]:
                    fa += f",afade=out:st={max(0, dur - S(fade['fade_out_duration'])):.4f}:d={S(fade['fade_out_duration'])}"
                sons.append(f"[{n}:a]aresample=48000,aformat=channel_layouts=stereo,volume={s['volume']}{fa},adelay={round(ini * 1000)}:all=1[s{n}]")
                n += 1
        ids = [x.rsplit("[", 1)[1][:-1] for x in sons]
        fil.append(f"[{base}]{YUV},format=yuv420p,setsar=1,setparams=colorspace=bt709:color_primaries=bt709:color_trc=bt709:range=tv[v]")
        fil += sons + ["".join(f"[{i}]" for i in ids) + f"amix=inputs={len(ids)}:normalize=0:duration=longest,atrim=0:{S(p.fim):.4f}[a]"]
        cod = ["-c:v", "libx264", "-profile:v", "high", "-preset", "slow", "-b:v", "15M", "-maxrate", "18M", "-bufsize", "30M", "-c:a", "aac", "-b:a", "256k"] if final else ["-c:v", "h264_videotoolbox", "-b:v", "6M", "-c:a", "aac", "-b:a", "192k"]
        cc.rodar([cc.FFMPEG, "-v", "error", "-y", *ent, "-filter_complex", ";".join(fil), "-map", "[v]", "-map", "[a]", "-t", f"{S(p.fim):.4f}", "-r", p.fps, *cod,
                  "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-color_range", "tv", "-ar", "48000", "-movflags", "+faststart", saida])
    return f"{'exportado' if final else 'prévia salva'} em {saida}" + ("" if not ruim else "\nnão desenhei: " + "; ".join(ruim))


if __name__ == "__main__":
    try:
        print(renderizar(sys.argv[1], sys.argv[2], int(sys.argv[3]) if len(sys.argv) > 3 else 960, "final" in sys.argv[4:]))
    except cc.Erro as e:
        sys.exit(str(e))
