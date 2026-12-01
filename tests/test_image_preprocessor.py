"""
Testes automatizados do Pré-processamento Visual e Classificador Binário Leve (100% CPU).
"""

import os
import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.image_preprocessor import (
    binarize_adaptive_for_ocr,
    classify_reading_mode,
    inspect_file_for_auto_routing,
    preprocess_document_image,
)


def _make_printed_doc(width=1000, height=1400) -> np.ndarray:
    img = np.full((height, width, 3), 250, dtype=np.uint8)
    lines = [
        "CERTIDAO DE NASCIMENTO - REGISTRO CIVIL",
        "OFICIO DE REGISTRO CIVIL DAS PESSOAS NATURAIS",
        "NOME COMPLETO: MARIA APARECIDA DA SILVA",
        "CPF: 123.456.789-00   DATA DE NASCIMENTO: 15/04/1980",
        "FILIACAO: JOSE DA SILVA E ANA MARIA DA SILVA",
        "NATURALIDADE: RIO DE JANEIRO - RJ",
        "MATRICULA: 091234 01 55 1980 1 00123 045 0012345 12",
        "AVERBACOES: NADA CONSTA ATE A PRESENTE DATA",
        "LOCAL E DATA: RIO DE JANEIRO, 10 DE MAIO DE 2024",
    ]
    y = 140
    for ln in lines:
        cv2.putText(img, ln, (80, y), cv2.FONT_HERSHEY_SIMPLEX, 0.72, (25, 25, 25), 2, cv2.LINE_AA)
        y += 95
    return img


def test_deskew_fine():
    base = _make_printed_doc()
    h, w = base.shape[:2]
    M = cv2.getRotationMatrix2D((w / 2, h / 2), 6.0, 1.0)
    tilted = cv2.warpAffine(base, M, (w, h), borderValue=(250, 250, 250))

    res = preprocess_document_image(tilted)
    assert abs(res.deskew_angle) >= 3.5, f"Esperava correção de inclinação ~6°, obteve {res.deskew_angle:.2f}°"
    assert res.elapsed_ms < 800, f"Pré-processamento muito lento: {res.elapsed_ms:.1f} ms"
    print(f"[OK] Deskew fino detectou e corrigiu {res.deskew_angle:.2f}° em {res.elapsed_ms:.1f} ms")


def test_shadow_and_faint_ink():
    # Simula papel antigo amarelado com caneta fraca (baixo contraste) + sombra
    img = np.full((1000, 800, 3), (185, 208, 220), dtype=np.uint8)  # papel amarelado (BGR)
    # Adiciona sombra gradual da esquerda para direita
    grad = np.linspace(0.62, 1.0, 800, dtype=np.float32).reshape(1, 800, 1)
    img = np.clip(img.astype(np.float32) * grad, 0, 255).astype(np.uint8)
    for idx in range(8):
        cv2.putText(
            img,
            f"LINHA ANTIGA COM TINTA FRACA {idx + 1}",
            (60, 120 + idx * 100),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.75,
            (130, 148, 156),  # contraste muito baixo!
            2,
            cv2.LINE_AA,
        )

    res = preprocess_document_image(img)
    assert res.shadow_corrected, "Deveria detectar e corrigir sombra/papel escuro"
    assert res.faint_ink_enhanced, "Deveria acionar realce seletivo de tinta fraca"

    # Verifica que a sombra foi removida (fundo ficou uniforme e claro) e o texto ganhou contraste
    orig_gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    proc_gray = cv2.cvtColor(res.image_bgr, cv2.COLOR_BGR2GRAY)
    orig_contrast = float(np.percentile(orig_gray, 90) - np.percentile(orig_gray, 0.5))
    proc_contrast = float(np.percentile(proc_gray, 90) - np.percentile(proc_gray, 0.5))
    assert proc_contrast >= orig_contrast, f"Contraste texto vs papel deveria melhorar: orig={orig_contrast:.1f}, proc={proc_contrast:.1f}"

    bin_img = binarize_adaptive_for_ocr(res.image_bgr)
    assert bin_img.shape == res.image_bgr.shape
    print(f"[OK] Realce de papel antigo/tinta fraca + binarização adaptativa validados ({res.elapsed_ms:.1f} ms)")


def test_blur_detection():
    img = _make_printed_doc()
    blurry = cv2.GaussianBlur(img, (21, 21), 0)
    dec = classify_reading_mode(blurry)
    assert dec.is_blurry, f"Esperava is_blurry=True, obteve blur_score={dec.blur_score}"
    print(f"[OK] Detecção de imagem borrada validada (blur_score={dec.blur_score})")


def test_printed_vs_handwritten_classifier():
    printed = _make_printed_doc()
    dec_p = classify_reading_mode(printed)
    assert dec_p.route == "OCR", f"Documento impresso deveria ir para OCR, obteve {dec_p}"
    print(f"[OK] Documento impresso -> {dec_p.route} (score={dec_p.handwritten_score}, {dec_p.elapsed_ms:.1f} ms)")

    # Simula anotação manuscrita com caneta azul cursiva/irregular em papel branco
    hw = np.full((1200, 900, 3), 248, dtype=np.uint8)
    rng = np.random.default_rng(42)
    for row in range(10):
        base_y = 120 + row * 95
        x = 60
        for _ in range(5):
            pts = []
            seg_len = int(rng.integers(70, 150))
            for dx in range(0, seg_len, 6):
                dy = int(np.sin(dx * 0.25) * rng.integers(8, 22) + rng.integers(-6, 7))
                pts.append([x + dx, base_y + dy])
            cv2.polylines(hw, [np.array(pts, dtype=np.int32)], False, (175, 70, 35), 2, cv2.LINE_AA)
            x += seg_len + int(rng.integers(18, 40))
    dec_h = classify_reading_mode(hw)
    assert dec_h.route == "VISION", f"Manuscrito com caneta azul deveria ir para VISION, obteve {dec_h}"
    print(f"[OK] Manuscrito sintético -> {dec_h.route} (score={dec_h.handwritten_score}, reasons={dec_h.reasons}, {dec_h.elapsed_ms:.1f} ms)")


if __name__ == "__main__":
    test_deskew_fine()
    test_shadow_and_faint_ink()
    test_blur_detection()
    test_printed_vs_handwritten_classifier()
    print("\nTODOS OS TESTES DE PRÉ-PROCESSAMENTO E CLASSIFICADOR BINÁRIO PASSARAM.")
