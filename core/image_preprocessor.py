"""
DocFiller v2.0 — Pré-processamento Visual e Classificador Binário Leve (100% CPU)
=================================================================================

Fornece duas camadas ultraleves (zero VRAM, 100% locais e gratuitas via OpenCV/NumPy):

1. Pré-processamento Adaptativo ("Endireitando e clareando"):
   - Auto-crop suave de margens escuras (ex.: foto de documento sobre mesa).
   - Deskew fino (±0.5° a ±15°) baseado na mediana dos ângulos de linhas de texto.
   - Realce adaptativo em 2 perfis:
       * Perfil Suave Colorido (CIELAB + divisão de fundo + CLAHE leve) para RG/CNH
         e documentos modernos com fundo colorido/marca d'água.
       * Perfil Realce de Tinta / Documento Antigo (divisão de fundo + escurecimento
         seletivo de traços fracos) para certidões amareladas e manuscritos com caneta fraca.
   - Helper `binarize_adaptive_for_ocr()` para 2ª passagem do RapidOCR em páginas
     com confiança baixa (< 0.78).

2. Classificador Binário Leve (Modo de Leitura Automático):
   - Decide em ~20–35 ms na CPU se uma página digitalizada/fotografada deve seguir
     pelo pipeline rápido de OCR impresso ("OCR") ou ir direto para o Agente de Visão
     ("VISION" — ex.: fichas manuscritas, rascunhos com caneta/setas), evitando
     desperdiçar segundos rodando OCR impresso em folhas escritas à mão.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Tuple

import numpy as np

try:
    import cv2
except ImportError:
    cv2 = None

try:
    import pymupdf as fitz
except ImportError:
    fitz = None


@dataclass
class PreprocessResult:
    """Resultado do pré-processamento visual de uma imagem BGR."""
    image_bgr: np.ndarray
    deskew_angle: float = 0.0
    cropped: bool = False
    shadow_corrected: bool = False
    faint_ink_enhanced: bool = False
    blur_score: float = 100.0
    is_blurry: bool = False
    elapsed_ms: float = 0.0


@dataclass
class BinaryRoutingDecision:
    """Decisão binária leve do modo de leitura ('OCR' vs 'VISION')."""
    route: str = "OCR"  # "OCR" | "VISION"
    handwritten_score: float = 0.0
    is_blurry: bool = False
    blur_score: float = 100.0
    reasons: List[str] = field(default_factory=list)
    elapsed_ms: float = 0.0


def _estimate_background_fast(gray_or_l: np.ndarray) -> np.ndarray:
    """
    Estima o mapa de iluminação/fundo em baixa resolução (< 5 ms mesmo em 300 DPI)
    usando fechamento morfológico + desfoque gaussiano.
    """
    h, w = gray_or_l.shape[:2]
    scale = max(1, int(max(h, w) / 320))
    small_w = max(16, w // scale)
    small_h = max(16, h // scale)
    small = cv2.resize(gray_or_l, (small_w, small_h), interpolation=cv2.INTER_AREA)
    k = max(11, (min(small_h, small_w) // 12) | 1)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
    bg_small = cv2.morphologyEx(small, cv2.MORPH_CLOSE, kernel)
    bg_small = cv2.GaussianBlur(bg_small, (k, k), 0)
    return cv2.resize(bg_small, (w, h), interpolation=cv2.INTER_LINEAR)


def _auto_crop_dark_borders(img_bgr: np.ndarray) -> Tuple[np.ndarray, bool]:
    """
    Remove bordas escuras externas (ex.: folha fotografada sobre mesa escura)
    sem jamais recortar documentos de fundo claro.
    """
    h, w = img_bgr.shape[:2]
    if h < 120 or w < 120:
        return img_bgr, False

    scale = min(1.0, 600.0 / max(h, w))
    small = cv2.resize(img_bgr, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA) if scale < 1.0 else img_bgr
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    sh, sw = gray.shape

    m_y = max(4, int(sh * 0.04))
    m_x = max(4, int(sw * 0.04))
    border_pixels = np.concatenate([
        gray[:m_y, :].ravel(),
        gray[-m_y:, :].ravel(),
        gray[:, :m_x].ravel(),
        gray[:, -m_x:].ravel(),
    ])
    center_crop = gray[int(sh * 0.2):int(sh * 0.8), int(sw * 0.2):int(sw * 0.8)]
    border_med = float(np.median(border_pixels))
    center_med = float(np.median(center_crop))

    # Só atua se a borda externa for claramente mais escura que o centro da folha
    if center_med - border_med < 45.0 or border_med > 125.0:
        return img_bgr, False

    thresh_val = int((border_med + center_med) * 0.5)
    _, mask = cv2.threshold(gray, thresh_val, 255, cv2.THRESH_BINARY)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (9, 9))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)

    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return img_bgr, False

    largest = max(contours, key=cv2.contourArea)
    x, y, bw, bh = cv2.boundingRect(largest)
    area_ratio = (bw * bh) / float(sw * sh)
    if area_ratio < 0.35 or area_ratio > 0.96:
        return img_bgr, False

    # Mapeia de volta para resolução original com margem de segurança de 1.5%
    pad_x = int(w * 0.015)
    pad_y = int(h * 0.015)
    ox1 = max(0, int(x / scale) - pad_x)
    oy1 = max(0, int(y / scale) - pad_y)
    ox2 = min(w, int((x + bw) / scale) + pad_x)
    oy2 = min(h, int((y + bh) / scale) + pad_y)

    if (ox2 - ox1) < w * 0.5 or (oy2 - oy1) < h * 0.5:
        return img_bgr, False

    return img_bgr[oy1:oy2, ox1:ox2].copy(), True


def _estimate_fine_skew_angle(gray: np.ndarray) -> float:
    """
    Estima inclinação fina (±0.5° a ±15°) usando a mediana dos ângulos de
    linhas de texto conectadas horizontalmente (muito resistente a ruído e colunas).
    """
    h, w = gray.shape[:2]
    scale = min(1.0, 1000.0 / max(h, w))
    small = cv2.resize(gray, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA) if scale < 1.0 else gray

    bg = _estimate_background_fast(small)
    norm = cv2.divide(small, np.maximum(bg, 1), scale=255)
    inv = cv2.adaptiveThreshold(
        norm, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 25, 12
    )

    # Remove pequenos pontos isolados e une caracteres na mesma linha
    k_w = max(15, int(small.shape[1] * 0.025))
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (k_w, 3))
    lines_mask = cv2.dilate(inv, kernel, iterations=1)

    contours, _ = cv2.findContours(lines_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    angles: List[float] = []
    weights: List[float] = []

    for cnt in contours:
        if len(cnt) < 5:
            continue
        (_, _), (rw, rh), angle = cv2.minAreaRect(cnt)
        if rw < 1 or rh < 1:
            continue
        # Normaliza para o lado longo ser a largura horizontal
        if rw < rh:
            rw, rh = rh, rw
            angle += 90.0
        while angle > 45.0:
            angle -= 90.0
        while angle < -45.0:
            angle += 90.0

        # Considera apenas blocos alongados (linhas reais) dentro de ±15°
        if rw >= 35 and (rw / max(rh, 1.0)) >= 2.8 and -15.0 <= angle <= 15.0:
            angles.append(float(angle))
            weights.append(float(rw))

    if len(angles) < 3:
        return 0.0

    # Mediana ponderada simples para descartar outliers (setas, rabiscos)
    order = np.argsort(angles)
    sorted_a = np.array(angles)[order]
    sorted_w = np.array(weights)[order]
    cum_w = np.cumsum(sorted_w)
    med_idx = int(np.searchsorted(cum_w, cum_w[-1] * 0.5))
    med_angle = float(sorted_a[min(med_idx, len(sorted_a) - 1)])

    # Verifica consistência: se os ângulos forem caóticos (desvio > 4.5°), não rotaciona
    iqr = float(np.percentile(sorted_a, 75) - np.percentile(sorted_a, 25))
    if iqr > 6.5:
        return 0.0

    if abs(med_angle) < 0.6 or abs(med_angle) > 15.0:
        return 0.0
    return med_angle


def _rotate_bgr_fine(img_bgr: np.ndarray, angle_deg: float) -> np.ndarray:
    """Rotaciona a imagem BGR mantendo todo o conteúdo visível e borda limpa."""
    h, w = img_bgr.shape[:2]
    center = (w / 2.0, h / 2.0)
    M = cv2.getRotationMatrix2D(center, angle_deg, 1.0)
    return cv2.warpAffine(
        img_bgr,
        M,
        (w, h),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_REPLICATE,
    )


def _enhance_lighting_and_ink(img_bgr: np.ndarray) -> Tuple[np.ndarray, bool, bool]:
    """
    Aplica realce adaptativo em 2 perfis:
    - Documentos coloridos modernos (RG/CNH) com sombra: normalização suave no canal L
      (CIELAB) + CLAHE leve, preservando cores e marcas d'água.
    - Documentos antigos/amarelados ou manuscritos com caneta fraca: divisão de fundo
      + escurecimento seletivo de traços fracos (fundo branco limpo + tinta reforçada,
      sem serrilhar curvas de letra cursiva).
    """
    lab = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2LAB)
    l_chan, a_chan, b_chan = cv2.split(lab)

    bg = _estimate_background_fast(l_chan)
    bg_p95 = float(np.percentile(bg, 95))
    bg_p05 = float(np.percentile(bg, 5))
    bg_p85 = float(np.percentile(bg, 85))
    l_p90 = float(np.percentile(l_chan, 90))
    l_p10 = float(np.percentile(l_chan, 10))

    shadow_spread = bg_p95 - bg_p05
    paper_darkness = 255.0 - bg_p85
    ink_contrast = l_p90 - l_p10

    # Verifica se a página já está limpa e com alto contraste
    needs_shadow_fix = shadow_spread > 26.0 or paper_darkness > 26.0
    needs_faint_ink = ink_contrast < 78.0 or (paper_darkness > 32.0 and ink_contrast < 115.0)

    if not needs_shadow_fix and not needs_faint_ink:
        return img_bgr, False, False

    # Verifica saturação para diferenciar documento colorido (RG/CNH) de papel monocromático/amarelado
    hsv = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2HSV)
    sat_chan = hsv[:, :, 1]
    sat_med = float(np.median(sat_chan))
    sat_std = float(np.std(sat_chan))
    # Papel antigo amarelado tem saturação moderada e uniforme; RG/CNH têm forte variação de cor/saturação
    is_colorful_doc = (sat_med >= 58.0) or (sat_med >= 32.0 and sat_std >= 28.0)

    # Divisão de fundo: neutraliza sombras e papel amarelado/escuro
    l_div = cv2.divide(l_chan, np.maximum(bg, 1), scale=255)

    if needs_faint_ink and not is_colorful_doc:
        # Perfil Realce de Tinta / Documento Antigo:
        # Usa percentil 0.2% (pixels reais de tinta) até 80% (papel) para esticar
        # traços de caneta fraca para escuro nítido mantendo o fundo branco limpo.
        p_low = float(np.percentile(l_div, 0.2))
        p_high = float(np.percentile(l_div, 80))
        span = max(p_high - p_low, 12.0)
        stretched = np.clip((l_div.astype(np.float32) - p_low) * (255.0 / span), 0.0, 255.0)
        # Curva gamma > 1 nos tons médios/escuros reforça caneta fraca sem binarizar duro
        norm01 = stretched / 255.0
        enhanced = np.where(norm01 < 0.88, np.power(norm01, 1.35), norm01)
        l_out = np.clip(enhanced * 255.0, 0, 255).astype(np.uint8)
        merged = cv2.merge([l_out, a_chan, b_chan])
        return cv2.cvtColor(merged, cv2.COLOR_LAB2BGR), True, True

    # Perfil Suave Colorido (preserva RG/CNH e selos coloridos)
    l_blend = cv2.addWeighted(l_div, 0.65, l_chan, 0.35, 0)
    clahe = cv2.createCLAHE(clipLimit=1.8, tileGridSize=(8, 8))
    l_out = clahe.apply(l_blend)
    merged = cv2.merge([l_out, a_chan, b_chan])
    return cv2.cvtColor(merged, cv2.COLOR_LAB2BGR), True, False


def measure_blur_score(img_bgr: np.ndarray) -> Tuple[float, bool]:
    """Calcula nitidez pela variância do Laplaciano (em resolução normalizada)."""
    if cv2 is None:
        return 100.0, False
    h, w = img_bgr.shape[:2]
    scale = min(1.0, 1000.0 / max(h, w))
    small = cv2.resize(img_bgr, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA) if scale < 1.0 else img_bgr
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    score = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    return score, (score < 42.0)


def preprocess_document_image(img_bgr: np.ndarray) -> PreprocessResult:
    """
    Executa o pipeline completo de pré-processamento visual 100% CPU:
    1. Auto-crop de bordas escuras (quando foto sobre mesa)
    2. Deskew fino (±0.5° a ±15°)
    3. Clareamento adaptativo + realce seletivo de tinta fraca
    4. Medição de nitidez (blur)
    """
    t0 = time.perf_counter()
    if cv2 is None or img_bgr is None or img_bgr.size == 0:
        return PreprocessResult(image_bgr=img_bgr)

    cur, cropped = _auto_crop_dark_borders(img_bgr)

    gray = cv2.cvtColor(cur, cv2.COLOR_BGR2GRAY)
    skew_angle = _estimate_fine_skew_angle(gray)
    if skew_angle != 0.0:
        cur = _rotate_bgr_fine(cur, skew_angle)

    cur, shadow_corrected, faint_ink = _enhance_lighting_and_ink(cur)
    blur_score, is_blurry = measure_blur_score(cur)

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return PreprocessResult(
        image_bgr=cur,
        deskew_angle=skew_angle,
        cropped=cropped,
        shadow_corrected=shadow_corrected,
        faint_ink_enhanced=faint_ink,
        blur_score=blur_score,
        is_blurry=is_blurry,
        elapsed_ms=elapsed_ms,
    )


def binarize_adaptive_for_ocr(img_bgr: np.ndarray) -> np.ndarray:
    """
    Gera versão binarizada adaptativa (divisão de fundo + limiar gaussiano local)
    usada como 2ª passagem de resgate no RapidOCR quando a 1ª leitura tem baixa
    confiança (< 0.78), especialmente útil para certidões antigas e tinta fraca.
    """
    if cv2 is None or img_bgr is None or img_bgr.size == 0:
        return img_bgr
    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    bg = _estimate_background_fast(gray)
    norm = cv2.divide(gray, np.maximum(bg, 1), scale=255)
    # Limiar adaptativo local (comportamento estilo Sauvola)
    binary = cv2.adaptiveThreshold(
        norm, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 31, 13
    )
    # Remove ruído pontual isolado sem apagar acentos
    binary = cv2.medianBlur(binary, 3)
    return cv2.cvtColor(binary, cv2.COLOR_GRAY2BGR)


def classify_reading_mode(img_bgr: np.ndarray, threshold: float = 0.62) -> BinaryRoutingDecision:
    """
    Classificador binário leve (100% CPU, ~20–35 ms, zero VRAM) para o Modo Automático.
    Decide se a página escaneada/fotografada é:
      - 'VISION' (manuscrito, ficha escrita à mão, rascunho livre com caneta/setas)
      - 'OCR'    (documento oficial/impresso legível pelo RapidOCR)

    Combina 4 sinais geométricos/cromáticos objetivos:
      1. Coeficiente de variação da altura dos componentes conectados (CCs)
      2. Fração de componentes largos/cursivos (palavras ligadas / traços soltos)
      3. Presença predominante de tinta de caneta azul/roxa sobre papel claro (HSV)
      4. Irregularidade da projeção horizontal das linhas de texto
    """
    t0 = time.perf_counter()
    if cv2 is None or img_bgr is None or img_bgr.size == 0:
        return BinaryRoutingDecision(route="OCR", handwritten_score=0.0)

    h, w = img_bgr.shape[:2]
    scale = min(1.0, 1200.0 / max(h, w))
    small = cv2.resize(img_bgr, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA) if scale < 1.0 else img_bgr
    sh, sw = small.shape[:2]
    img_area = float(sh * sw)

    blur_score, is_blurry = measure_blur_score(small)
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    bg = _estimate_background_fast(gray)
    norm = cv2.divide(gray, np.maximum(bg, 1), scale=255)

    inv = cv2.adaptiveThreshold(
        norm, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 25, 14
    )

    num_labels, _labels, stats, _centroids = cv2.connectedComponentsWithStats(inv, connectivity=8)

    heights: List[float] = []
    widths: List[float] = []
    wide_cursive_count = 0
    valid_ccs = 0

    for i in range(1, num_labels):
        cw = int(stats[i, cv2.CC_STAT_WIDTH])
        ch = int(stats[i, cv2.CC_STAT_HEIGHT])
        area = int(stats[i, cv2.CC_STAT_AREA])
        # Filtra ruído microscópico e molduras/bordas gigantes
        if area < 12 or area > img_area * 0.04:
            continue
        if ch < 5 or cw < 2 or ch > sh * 0.15 or cw > sw * 0.65:
            continue
        # Ignora linhas retas de tabela/borda (muito finas e muito largas ou muito altas)
        if (cw > sw * 0.25 and ch <= 6) or (ch > sh * 0.25 and cw <= 6):
            continue

        valid_ccs += 1
        heights.append(float(ch))
        widths.append(float(cw))
        if cw >= 2.2 * ch and ch >= 7:
            wide_cursive_count += 1

    score = 0.0
    reasons: List[str] = []

    if valid_ccs < 20:
        # Pouquíssimos componentes detectáveis -> melhor deixar o VLM inspecionar
        score += 0.35
        reasons.append(f"poucos componentes detectáveis ({valid_ccs})")
    else:
        h_arr = np.array(heights, dtype=np.float32)
        h_med = float(np.median(h_arr))
        h_iqr = float(np.percentile(h_arr, 75) - np.percentile(h_arr, 25))
        h_cv = float(np.std(h_arr) / max(float(np.mean(h_arr)), 1.0))
        iqr_ratio = h_iqr / max(h_med, 1.0)
        wide_ratio = wide_cursive_count / float(valid_ccs)

        # Sinal 1: Alta variância de altura (manuscrito varia muito; impresso é uniforme)
        if h_cv >= 0.68 or iqr_ratio >= 0.72:
            score += 0.34
            reasons.append(f"altura irregular dos traços (CV={h_cv:.2f})")
        elif h_cv >= 0.54 or iqr_ratio >= 0.55:
            score += 0.18
            reasons.append(f"variação moderada de altura (CV={h_cv:.2f})")

        # Sinal 2: Componentes largos/cursivos (palavras ligadas à mão)
        if wide_ratio >= 0.16:
            score += 0.32
            reasons.append(f"traços/palavras conectadas ({wide_ratio:.0%})")
        elif wide_ratio >= 0.10:
            score += 0.16
            reasons.append(f"algumas conexões cursivas ({wide_ratio:.0%})")

    # Sinal 3: Tinta de caneta azul/roxa sobre papel claro (muito comum em fichas manuscritas)
    hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
    paper_is_light = float(np.median(hsv[:, :, 2])) > 160.0 and float(np.median(hsv[:, :, 1])) < 35.0
    if paper_is_light:
        ink_mask = inv > 0
        ink_pixels = int(np.count_nonzero(ink_mask))
        if ink_pixels > 200:
            hue = hsv[:, :, 0]
            sat = hsv[:, :, 1]
            val = hsv[:, :, 2]
            blue_pen = ink_mask & (hue >= 95) & (hue <= 145) & (sat >= 42) & (val >= 20) & (val <= 225)
            pen_ratio = float(np.count_nonzero(blue_pen)) / float(ink_pixels)
            if pen_ratio >= 0.30:
                score += 0.65
                reasons.append(f"tinta de caneta azul predominante ({pen_ratio:.0%})")
            elif pen_ratio >= 0.18:
                score += 0.45
                reasons.append(f"tinta de caneta azul detectada ({pen_ratio:.0%})")
            elif pen_ratio >= 0.10:
                score += 0.22
                reasons.append(f"indício de caneta azul ({pen_ratio:.0%})")

    # Sinal 4: Irregularidade da projeção horizontal (linhas onduladas vs. alinhadas)
    proj = np.sum(inv > 0, axis=1).astype(np.float32)
    proj_smooth = cv2.GaussianBlur(proj.reshape(-1, 1), (1, 9), 0).ravel()
    nonzero_rows = proj_smooth[proj_smooth > 2.0]
    if nonzero_rows.size > 20:
        # Mede quão "limpos" são os espaços entre linhas (documentos impressos têm muitos zeros)
        valley_ratio = float(np.mean(proj_smooth <= max(2.0, float(np.percentile(proj_smooth, 25)) * 0.5)))
        if valley_ratio < 0.22 and valid_ccs >= 30:
            score += 0.14
            reasons.append(f"linhas irregulares/sem espaçamento uniforme")

    score = max(0.0, min(1.0, score))
    route = "VISION" if score >= threshold else "OCR"
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    return BinaryRoutingDecision(
        route=route,
        handwritten_score=round(score, 3),
        is_blurry=is_blurry,
        blur_score=round(blur_score, 1),
        reasons=reasons,
        elapsed_ms=round(elapsed_ms, 1),
    )


def inspect_file_for_auto_routing(file_path: str | Path) -> Tuple[bool, Optional[BinaryRoutingDecision]]:
    """
    Inspeciona rapidamente a 1ª página de um arquivo para o Modo Automático:
    - Se for PDF com camada de texto nativa (>= 50 chars alfanuméricos), retorna
      (True, None) em < 5 ms (vai direto para extração nativa PyMuPDF).
    - Caso contrário (imagem ou PDF escaneado), renderiza a 1ª página, aplica o
      classificador binário leve e retorna (False, BinaryRoutingDecision).
    """
    p = Path(file_path)
    if not p.exists():
        return False, None

    ext = p.suffix.lower()
    if ext == ".pdf":
        if fitz is None:
            return False, None
        try:
            with fitz.open(str(p)) as doc:
                if len(doc) == 0:
                    return False, None
                page0 = doc[0]
                native = page0.get_text("text").strip()
                if sum(1 for c in native if c.isalnum()) >= 50:
                    return True, None
                # Renderiza a 1ª página em ~150 DPI (rápido e suficiente para classificar)
                rect = page0.rect
                longest = max(rect.width, rect.height, 1.0)
                scale = min(1400.0 / longest, 2.0)
                pix = page0.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
                img_rgb = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, 3)
                if cv2 is not None:
                    img_bgr = cv2.cvtColor(img_rgb, cv2.COLOR_RGB2BGR)
                    return False, classify_reading_mode(img_bgr)
        except Exception:
            return False, None
    elif ext in (".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff"):
        if cv2 is None:
            return False, None
        try:
            data = np.fromfile(str(p), dtype=np.uint8)
            img_bgr = cv2.imdecode(data, cv2.IMREAD_COLOR)
            if img_bgr is not None:
                return False, classify_reading_mode(img_bgr)
        except Exception:
            return False, None

    return False, None
