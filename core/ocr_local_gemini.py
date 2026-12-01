"""
DocFiller — OCR Híbrido Local (PyMuPDF + RapidOCR Modelo Latino)
================================================================

Implementa a extração óptica 100% local e offline para o pipeline v2.0:
1. PDFs com camada de texto nativo: Extração direta instantânea via PyMuPDF (confiança 1.0).
2. Imagens (PNG, JPG, TIFF) e PDFs digitalizados:
   - Motor primário: RapidOCR (ONNX Runtime) configurado explicitamente com o modelo
     de reconhecimento Latino (latin_PP-OCRv3_rec_infer.onnx + latin_dict.txt),
     preservando acentuação e cedilha do português brasileiro (Ç, Ã, Õ, Á, É, Í, Ó, Ú, Â, Ê).
   - Detecção e correção automática de scans deitados (90° / 270°) antes do agrupamento.
   - Reconstrução espacial de linhas pelas bounding boxes (ordenando top-to-bottom e
     agrupando colunas da mesma linha horizontal com '|').
   - Fallback para Tesseract 5.4 embutido caso o RapidOCR não esteja disponível.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional, Tuple, List

import numpy as np
from PIL import Image, ImageEnhance, ImageFilter

try:
    import cv2
except ImportError:
    cv2 = None

try:
    import pymupdf as fitz  # PyMuPDF
except ImportError:
    fitz = None

try:
    from rapidocr_onnxruntime import RapidOCR
except ImportError:
    RapidOCR = None

try:
    import pytesseract
except ImportError:
    pytesseract = None


# Instância singleton em memória para evitar recarregar sessões ONNX a cada página
_RAPIDOCR_SINGLETON: Optional["RapidOCR"] = None
_RAPIDOCR_IS_LATIN: bool = False


def get_rapidocr_engine() -> Tuple[Optional["RapidOCR"], bool]:
    """
    Inicializa (uma única vez) e retorna o motor RapidOCR configurado com o modelo Latino.
    Retorna (engine, is_latin_model).
    """
    global _RAPIDOCR_SINGLETON, _RAPIDOCR_IS_LATIN
    if RapidOCR is None:
        return None, False

    if _RAPIDOCR_SINGLETON is not None:
        return _RAPIDOCR_SINGLETON, _RAPIDOCR_IS_LATIN

    from core.paths import get_latin_rapidocr_paths
    rec_model_path, rec_keys_path = get_latin_rapidocr_paths()

    try:
        if rec_model_path:
            kwargs = {
                "rec_model_path": rec_model_path,
                "text_score": 0.45,
                "det_unclip_ratio": 1.6,
                "det_box_thresh": 0.45,
            }
            if rec_keys_path:
                kwargs["rec_keys_path"] = rec_keys_path
            _RAPIDOCR_SINGLETON = RapidOCR(**kwargs)
            _RAPIDOCR_IS_LATIN = True
        else:
            _RAPIDOCR_SINGLETON = RapidOCR(text_score=0.45)
            _RAPIDOCR_IS_LATIN = False
    except Exception as e:
        print(f"[OCR] Aviso ao carregar RapidOCR Latino ({e}), tentando padrão...")
        try:
            _RAPIDOCR_SINGLETON = RapidOCR(text_score=0.45)
            _RAPIDOCR_IS_LATIN = False
        except Exception:
            _RAPIDOCR_SINGLETON = None
            _RAPIDOCR_IS_LATIN = False

    return _RAPIDOCR_SINGLETON, _RAPIDOCR_IS_LATIN


class HybridOCR:
    """
    Motor de extração de texto híbrido (Texto Nativo PyMuPDF + RapidOCR ONNX Latino).
    """

    def __init__(
        self,
        tesseract_cmd: str | None = None,
        poppler_path: str | None = None,
        lang: str = "por",
    ):
        self.lang = lang
        self.last_confidence: float = 1.0
        self.last_page_confidences: List[float] = []

        # Mantém configuração do Tesseract apenas como fallback secundário
        from core.paths import get_default_tesseract_path, get_tessdata_prefix
        chosen_cmd = tesseract_cmd or get_default_tesseract_path()
        if not chosen_cmd or not os.path.isfile(chosen_cmd):
            fallback_cmd = get_default_tesseract_path()
            if os.path.isfile(fallback_cmd):
                chosen_cmd = fallback_cmd

        if chosen_cmd and pytesseract is not None and os.path.exists(chosen_cmd):
            pytesseract.pytesseract.tesseract_cmd = chosen_cmd
            tessdata_dir = get_tessdata_prefix(chosen_cmd)
            if tessdata_dir:
                os.environ["TESSDATA_PREFIX"] = tessdata_dir

    # ──────────────────────────────────────────────────────────────────
    # API Pública
    # ──────────────────────────────────────────────────────────────────

    def extract_text(self, file_path: str | Path) -> str:
        """
        Extrai o texto completo de um PDF ou imagem e atualiza self.last_confidence.
        """
        pages, confidences, avg_conf = self.extract_pages_with_meta(file_path)
        self.last_page_confidences = confidences
        self.last_confidence = avg_conf
        if len(pages) == 1:
            return pages[0]
        return "\n\n".join(f"--- PÁGINA {i + 1} ---\n{p}" for i, p in enumerate(pages))

    def extract_pages(self, file_path: str | Path) -> list[str]:
        """
        Retorna uma lista com o texto de cada página do arquivo (1 item por página)
        e atualiza self.last_page_confidences e self.last_confidence.
        """
        pages, confidences, avg_conf = self.extract_pages_with_meta(file_path)
        self.last_page_confidences = confidences
        self.last_confidence = avg_conf
        return pages

    def extract_pages_with_meta(
        self, file_path: str | Path
    ) -> Tuple[List[str], List[float], float]:
        """
        Retorna (lista_de_textos_por_pagina, lista_de_confiancas_por_pagina, confianca_media_geral).
        Decide página a página entre camada de texto vetorial nativa e OCR óptico.
        """
        path = Path(file_path)
        if not path.exists():
            raise FileNotFoundError(f"Arquivo não encontrado: {path}")

        ext = path.suffix.lower()

        if ext == ".pdf":
            if fitz is None:
                raise ImportError("PyMuPDF (fitz) não está instalado. Execute: pip install PyMuPDF")
            pages_text: List[str] = []
            pages_conf: List[float] = []
            doc = fitz.open(path)
            try:
                for page in doc:
                    native = page.get_text("text").strip()
                    alnum_count = sum(1 for c in native if c.isalnum())
                    if alnum_count >= 50:
                        pages_text.append(native)
                        pages_conf.append(1.0)
                    else:
                        text, conf = self._ocr_pdf_page(page)
                        pages_text.append(text)
                        pages_conf.append(conf)
            finally:
                doc.close()

            avg_conf = (sum(pages_conf) / len(pages_conf)) if pages_conf else 0.0
            self.last_page_confidences = pages_conf
            self.last_confidence = avg_conf
            return pages_text, pages_conf, avg_conf

        elif ext in [".png", ".jpg", ".jpeg", ".tiff", ".tif", ".bmp"]:
            img = Image.open(path)
            text, conf = self._ocr_pil_image(img)
            self.last_page_confidences = [conf]
            self.last_confidence = conf
            return [text], [conf], conf

        else:
            raise ValueError(f"Formato de arquivo não suportado: {ext}")

    # ──────────────────────────────────────────────────────────────────
    # Pipeline RapidOCR com Rotação 90°/270° e Reconstrução Espacial
    # ──────────────────────────────────────────────────────────────────

    def _ocr_pdf_page(self, page) -> Tuple[str, float]:
        """Renderiza uma página de PDF em 300 DPI e executa o motor de OCR óptico."""
        zoom = 300 / 72
        pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
        img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
        return self._ocr_pil_image(img)

    def _ocr_pil_image(self, img: Image.Image) -> Tuple[str, float]:
        """
        Executa pré-processamento visual (auto-crop, deskew fino, clareamento/realce de tinta)
        e roda RapidOCR (com 2ª passagem binarizada adaptativa se confiança < 0.78).
        """
        rgb_img = img.convert("RGB")
        engine, _ = get_rapidocr_engine()

        if engine is not None:
            img_np = np.array(rgb_img)
            # RapidOCR espera BGR quando recebe np.ndarray
            if cv2 is not None:
                img_bgr = cv2.cvtColor(img_np, cv2.COLOR_RGB2BGR)
            else:
                img_bgr = img_np[:, :, ::-1].copy()

            # 1. Pré-processamento visual adaptativo em CPU (endireitando e clareando)
            try:
                from core.image_preprocessor import (
                    binarize_adaptive_for_ocr,
                    preprocess_document_image,
                )
                pre = preprocess_document_image(img_bgr)
                work_bgr = pre.image_bgr
            except Exception:
                binarize_adaptive_for_ocr = None
                work_bgr = img_bgr

            text, conf = self._run_rapidocr_with_orientation_check(engine, work_bgr)

            # 2. 2ª passagem com binarização adaptativa para documentos antigos / caneta fraca
            if binarize_adaptive_for_ocr is not None and cv2 is not None and (not text.strip() or conf < 0.78):
                try:
                    bin_bgr = binarize_adaptive_for_ocr(work_bgr)
                    text_bin, conf_bin = self._run_rapidocr_with_orientation_check(engine, bin_bgr)
                    if text_bin.strip() and (conf_bin > conf + 0.02 or not text.strip()):
                        text, conf = text_bin, conf_bin
                except Exception:
                    pass

            if text.strip():
                return text, conf

        # Fallback secundário para Tesseract caso o RapidOCR não esteja disponível
        return self._run_tesseract_fallback(rgb_img)

    def _run_rapidocr_with_orientation_check(
        self, engine: "RapidOCR", img_bgr: np.ndarray
    ) -> Tuple[str, float]:
        """
        Executa RapidOCR na orientação original (0°) com use_cls=False para medir a orientação real
        no plano da página e verifica se o scan está deitado (90° / 270°) ou de cabeça para baixo (180°).
        Ao avaliar as rotações candidatas com use_cls=False, apenas a orientação verdadeiramente em pé (0°)
        obtém alta confiança, garantindo que as bounding boxes fiquem na ordem correta (topo -> rodapé).
        """
        res_0, _ = engine(img_bgr, use_cls=False)
        vertical_ratio_0, mean_conf_0, quality_0 = self._evaluate_orientation_metrics(res_0 or [])

        best_res = res_0
        best_quality = quality_0

        # Se a página não teve leitura confiável em 0° (caixas verticais > 35%, confiança < 0.72 ou vazia),
        # testa as rotações ortogonais (90°, 270° e 180°) com use_cls=False para achar o topo real da página.
        if cv2 is not None and (not res_0 or vertical_ratio_0 > 0.35 or mean_conf_0 < 0.72):
            candidates = (
                cv2.ROTATE_90_CLOCKWISE,
                cv2.ROTATE_90_COUNTERCLOCKWISE,
                cv2.ROTATE_180,
            )
            for rot_code in candidates:
                rotated_img = cv2.rotate(img_bgr, rot_code)
                res_rot, _ = engine(rotated_img, use_cls=False)
                if not res_rot:
                    continue
                v_ratio, m_conf, quality = self._evaluate_orientation_metrics(res_rot)
                if quality > best_quality * 1.05:
                    best_quality = quality
                    best_res = res_rot

        if not best_res:
            return "", 0.0

        return self._reconstruct_spatial_lines(best_res)

    @staticmethod
    def _evaluate_orientation_metrics(ocr_result: list) -> Tuple[float, float, float]:
        """
        Analisa a geometria das bounding boxes e scores do RapidOCR.
        Retorna (proporcao_caixas_verticais, confianca_media_ponderada, score_qualidade_orientacao).
        """
        if not ocr_result:
            return 0.0, 0.0, 0.0

        multi_char_boxes = 0
        vertical_boxes = 0
        weighted_score_sum = 0.0
        total_chars = 0

        for item in ocr_result:
            box, text, score = item[0], str(item[1]).strip(), float(item[2])
            if not text:
                continue
            n_chars = len(text)
            weighted_score_sum += score * n_chars
            total_chars += n_chars

            if n_chars >= 4:
                xs = [pt[0] for pt in box]
                ys = [pt[1] for pt in box]
                x_span = max(1.0, max(xs) - min(xs))
                y_span = max(1.0, max(ys) - min(ys))
                multi_char_boxes += 1
                if y_span > 1.8 * x_span:
                    vertical_boxes += 1

        vertical_ratio = (vertical_boxes / multi_char_boxes) if multi_char_boxes > 0 else 0.0
        mean_conf = (weighted_score_sum / total_chars) if total_chars > 0 else 0.0
        horizontal_bonus = 1.0 - (0.65 * vertical_ratio)
        quality = mean_conf * horizontal_bonus * min(total_chars, 250)
        return vertical_ratio, mean_conf, quality

    @staticmethod
    def _reconstruct_spatial_lines(ocr_result: list) -> Tuple[str, float]:
        """
        Reconstrói o texto da página ordenando as bounding boxes de cima para baixo (eixo Y)
        e agrupando caixas da mesma linha horizontal da esquerda para a direita (eixo X).
        Caixas na mesma linha com espaçamento de coluna são unidas com ' | ', mantendo
        rótulos e valores alinhados (ex: 'NOME: JOÃO DA SILVA | CPF: 123.456.789-00').
        """
        if not ocr_result:
            return "", 0.0

        parsed_boxes = []
        weighted_conf_sum = 0.0
        total_chars = 0

        for item in ocr_result:
            box, text, score = item[0], str(item[1]).strip(), float(item[2])
            if not text:
                continue

            xs = [float(pt[0]) for pt in box]
            ys = [float(pt[1]) for pt in box]
            x_min, x_max = min(xs), max(xs)
            y_min, y_max = min(ys), max(ys)
            y_center = 0.5 * (y_min + y_max)
            height = max(6.0, y_max - y_min)

            parsed_boxes.append({
                "x_min": x_min,
                "x_max": x_max,
                "y_min": y_min,
                "y_max": y_max,
                "y_center": y_center,
                "height": height,
                "text": text,
                "score": score,
            })

            n_chars = len(text)
            weighted_conf_sum += score * n_chars
            total_chars += n_chars

        if not parsed_boxes:
            return "", 0.0

        # Ordena inicialmente pelo centro vertical (y_center)
        parsed_boxes.sort(key=lambda b: (b["y_center"], b["x_min"]))

        # Agrupa em linhas visuais horizontais
        lines: List[List[dict]] = []
        for b in parsed_boxes:
            if not lines:
                lines.append([b])
                continue

            current_line = lines[-1]
            line_mean_y = sum(x["y_center"] for x in current_line) / len(current_line)
            line_mean_h = sum(x["height"] for x in current_line) / len(current_line)

            # Se o centro vertical da caixa está dentro de 55% da altura média da linha atual,
            # pertence à mesma linha visual
            if abs(b["y_center"] - line_mean_y) <= 0.55 * max(line_mean_h, b["height"]):
                current_line.append(b)
            else:
                lines.append([b])

        output_lines: List[str] = []
        for line in lines:
            # Ordena da esquerda para a direita dentro da mesma linha
            line.sort(key=lambda b: b["x_min"])
            line_parts = [line[0]["text"]]
            prev_box = line[0]

            for curr_box in line[1:]:
                gap = curr_box["x_min"] - prev_box["x_max"]
                avg_h = 0.5 * (prev_box["height"] + curr_box["height"])
                # Se a distância horizontal for maior que 1.2x a altura da fonte,
                # separa com ' | ' (colunas adjacentes em RG/CNH/Tabelas)
                if gap > 1.2 * avg_h:
                    line_parts.append(" | " + curr_box["text"])
                else:
                    line_parts.append(" " + curr_box["text"])
                prev_box = curr_box

            output_lines.append("".join(line_parts))

        mean_confidence = (weighted_conf_sum / total_chars) if total_chars > 0 else 0.0
        return "\n".join(output_lines), round(mean_confidence, 4)

    # ──────────────────────────────────────────────────────────────────
    # Fallback Secundário (Tesseract)
    # ──────────────────────────────────────────────────────────────────

    def _run_tesseract_fallback(self, raw_img: Image.Image) -> Tuple[str, float]:
        """Fallback caso o RapidOCR não esteja instalado no ambiente."""
        if pytesseract is None:
            raise ImportError("Nem RapidOCR nem pytesseract estão disponíveis.")
        processed_img = self._preprocess_image(raw_img)
        text = pytesseract.image_to_string(processed_img, lang=self.lang)
        return text, 0.75

    @staticmethod
    def _preprocess_image(img: Image.Image) -> Image.Image:
        img = img.convert("L")
        enhancer = ImageEnhance.Contrast(img)
        img = enhancer.enhance(1.5)
        img = img.filter(ImageFilter.SHARPEN)
        return img
