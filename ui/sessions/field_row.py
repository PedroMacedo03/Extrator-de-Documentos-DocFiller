"""
DocFiller v2.0 — Linha de Atributo Minimalista (Estilo Linear / Raycast)
========================================================================
- Clique simples: seleciona a linha e revela o botão Editar (ícone SVG) no extremo direito,
  permitindo selecionar o texto com o mouse sem entrar em edição por acidente.
- Duplo clique: copia o valor do atributo para a área de transferência.
- Zero emojis, zero abreviações, zero reticências.
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt, Signal, QEvent, QSize
from PySide6.QtGui import QAction, QCursor
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QLineEdit, QMenu, QPushButton, QSizePolicy, QWidget
)

from core.entity_resolver_gemini import ConsolidatedField
from ui.theme_minimal import tokens, svg_icon


class AttributeFieldRow(QFrame):
    """Linha limpa de atributo dentro do cartão de Dados Consolidados."""

    row_selected = Signal(object)               # Emite self no clique simples
    value_copied = Signal(str, str)             # (label, valor_copiado)
    override_saved = Signal(str, object)        # (field_key, novo_valor_str_ou_None)

    def __init__(self, field_key: str, label_text: str, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.field_key = field_key
        self.label_text = label_text
        self.current_field: Optional[ConsolidatedField] = None
        self._is_selected: bool = False
        self._is_editing: bool = False

        self.setObjectName("AttributeFieldRow")
        self.setCursor(Qt.PointingHandCursor)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._show_context_menu)

        self._init_ui()
        self._apply_row_style()

    def _init_ui(self):
        t = tokens()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 9, 10, 9)
        layout.setSpacing(10)

        # Rótulo do atributo
        self.lbl_name = QLabel(self.label_text, self)
        self.lbl_name.setMinimumWidth(145)
        self.lbl_name.setMaximumWidth(165)
        self.lbl_name.setStyleSheet(f"font-weight: 500; font-size: 12px; color: {t['fg_muted']}; background: transparent;")
        self.lbl_name.installEventFilter(self)
        layout.addWidget(self.lbl_name)

        # Valor em modo leitura (selecionável com mouse sem acionar edição)
        self.lbl_value = QLabel("NÃO ENCONTRADO", self)
        self.lbl_value.setWordWrap(True)
        self.lbl_value.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.lbl_value.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.lbl_value.setCursor(Qt.IBeamCursor)
        self.lbl_value.installEventFilter(self)
        layout.addWidget(self.lbl_value, 1)

        # Editor inline (oculto por padrão)
        self.edit_input = QLineEdit(self)
        self.edit_input.setPlaceholderText(f"Digite {self.label_text}")
        self.edit_input.setFixedHeight(28)
        self.edit_input.setStyleSheet(
            f"QLineEdit {{ padding: 0 8px; font-size: 12px; color: {t['fg']}; "
            f"background: {t['bg']}; border: 1px solid {t['primary']}; border-radius: 5px; }}"
        )
        self.edit_input.returnPressed.connect(self._save_inline_edit)
        self.edit_input.installEventFilter(self)
        self.edit_input.hide()
        layout.addWidget(self.edit_input, 1)

        # Pill de Divergência entre documentos (ícone SVG, sem emoji)
        self.btn_conflict = QPushButton("Divergência", self)
        self.btn_conflict.setIcon(svg_icon("alert", t["warning"], 13))
        self.btn_conflict.setIconSize(QSize(13, 13))
        self.btn_conflict.setFixedHeight(24)
        self.btn_conflict.setCursor(Qt.PointingHandCursor)
        self.btn_conflict.setStyleSheet(
            f"QPushButton {{ border: 1px solid {t['warning']}; background: {t['warning_soft']}; "
            f"color: {t['warning']}; border-radius: 5px; font-size: 11px; font-weight: 600; padding: 0 7px; }}"
            f"QPushButton:hover {{ background: {t['warning']}; color: #111111; }}"
        )
        self.btn_conflict.clicked.connect(self._show_conflict_menu)
        self.btn_conflict.hide()
        layout.addWidget(self.btn_conflict)

        # Indicador discreto de edição manual (override)
        self.lbl_override_badge = QLabel("Editado", self)
        self.lbl_override_badge.setStyleSheet(
            f"font-size: 11px; font-weight: 600; color: {t['primary']}; "
            f"background: {t['primary_soft']}; border-radius: 4px; padding: 2px 6px;"
        )
        self.lbl_override_badge.setToolTip("Editado manualmente (clique com o botão direito para restaurar valor extraído)")
        self.lbl_override_badge.hide()
        layout.addWidget(self.lbl_override_badge)

        # Botão Editar (revelado no extremo direito ao selecionar a linha)
        self.btn_edit = QPushButton("Editar", self)
        self.btn_edit.setIcon(svg_icon("edit", t["fg"], 12))
        self.btn_edit.setIconSize(QSize(12, 12))
        self.btn_edit.setFixedHeight(24)
        self.btn_edit.setCursor(Qt.PointingHandCursor)
        self.btn_edit.setToolTip(f"Editar {self.label_text}")
        self.btn_edit.setStyleSheet(
            f"QPushButton {{ border: 1px solid {t['border_strong']}; background: {t['card']}; "
            f"color: {t['fg']}; border-radius: 5px; font-size: 11px; font-weight: 500; padding: 0 8px; }}"
            f"QPushButton:hover {{ border-color: {t['primary']}; color: {t['primary']}; }}"
        )
        self.btn_edit.clicked.connect(self.start_inline_edit)
        self.btn_edit.hide()
        layout.addWidget(self.btn_edit)

        # Botões Salvar e Cancelar da edição inline
        self.btn_save = QPushButton("", self)
        self.btn_save.setIcon(svg_icon("check", t["primary_fg"], 13))
        self.btn_save.setIconSize(QSize(13, 13))
        self.btn_save.setFixedSize(26, 26)
        self.btn_save.setCursor(Qt.PointingHandCursor)
        self.btn_save.setToolTip("Salvar alteração")
        self.btn_save.setStyleSheet(
            f"QPushButton {{ border: none; background: {t['primary']}; border-radius: 5px; }}"
            f"QPushButton:hover {{ background: {t['primary_hover']}; }}"
        )
        self.btn_save.clicked.connect(self._save_inline_edit)
        self.btn_save.hide()
        layout.addWidget(self.btn_save)

        self.btn_cancel = QPushButton("", self)
        self.btn_cancel.setIcon(svg_icon("x", t["fg_muted"], 13))
        self.btn_cancel.setIconSize(QSize(13, 13))
        self.btn_cancel.setFixedSize(26, 26)
        self.btn_cancel.setCursor(Qt.PointingHandCursor)
        self.btn_cancel.setToolTip("Cancelar edição")
        self.btn_cancel.setStyleSheet(
            f"QPushButton {{ border: 1px solid {t['border']}; background: {t['card']}; border-radius: 5px; }}"
            f"QPushButton:hover {{ border-color: {t['error']}; }}"
        )
        self.btn_cancel.clicked.connect(self.cancel_inline_edit)
        self.btn_cancel.hide()
        layout.addWidget(self.btn_cancel)

    def set_field(self, field: Optional[ConsolidatedField]):
        self.cancel_inline_edit()
        self.current_field = field
        t = tokens()

        if field is None or not field.display_value:
            self.lbl_value.setText("NÃO ENCONTRADO")
            self.lbl_value.setStyleSheet(
                f"font-size: 12px; font-style: italic; color: {t['fg_subtle']}; background: transparent;"
            )
            self.btn_conflict.hide()
            self.lbl_override_badge.hide()
            return

        self.lbl_value.setText(field.display_value)
        self.lbl_value.setStyleSheet(
            f"font-size: 12px; font-weight: 600; color: {t['fg']}; background: transparent;"
        )

        if field.has_conflict:
            alt_lines = [f"• {a.value} ({a.doc_type} — {a.doc_name})" for a in field.alternatives]
            self.btn_conflict.setToolTip("Divergência encontrada entre documentos:\n" + "\n".join(alt_lines))
            self.btn_conflict.show()
        else:
            self.btn_conflict.hide()

        if field.is_overridden:
            self.lbl_override_badge.show()
        else:
            self.lbl_override_badge.hide()

    def set_selected(self, selected: bool):
        self._is_selected = selected
        if not self._is_editing:
            self.btn_edit.setVisible(selected)
        self._apply_row_style()

    def _apply_row_style(self):
        t = tokens()
        if self._is_editing:
            self.setStyleSheet(
                f"QFrame#AttributeFieldRow {{ background-color: {t['primary_soft']}; "
                f"border-bottom: 1px solid {t['border']}; }}"
            )
        elif self._is_selected:
            self.setStyleSheet(
                f"QFrame#AttributeFieldRow {{ background-color: {t['sidebar']}; "
                f"border-bottom: 1px solid {t['border']}; }}"
            )
        else:
            self.setStyleSheet(
                f"QFrame#AttributeFieldRow {{ background-color: transparent; "
                f"border-bottom: 1px solid {t['border']}; }}"
                f"QFrame#AttributeFieldRow:hover {{ background-color: {t['card_hover']}; }}"
            )

    def start_inline_edit(self):
        if self._is_editing:
            return
        self._is_editing = True
        current_val = self.current_field.display_value if self.current_field else ""
        self.edit_input.setText(current_val)
        self.lbl_value.hide()
        self.btn_edit.hide()
        self.btn_conflict.hide()
        self.lbl_override_badge.hide()
        self.edit_input.show()
        self.btn_save.show()
        self.btn_cancel.show()
        self.edit_input.setFocus()
        self.edit_input.selectAll()
        self._apply_row_style()

    def cancel_inline_edit(self):
        if not self._is_editing:
            return
        self._is_editing = False
        self.edit_input.hide()
        self.btn_save.hide()
        self.btn_cancel.hide()
        self.lbl_value.show()
        if self.current_field:
            if self.current_field.has_conflict:
                self.btn_conflict.show()
            if self.current_field.is_overridden:
                self.lbl_override_badge.show()
        self.btn_edit.setVisible(self._is_selected)
        self._apply_row_style()

    def _save_inline_edit(self):
        new_val = self.edit_input.text().strip().upper()
        self._is_editing = False
        self.edit_input.hide()
        self.btn_save.hide()
        self.btn_cancel.hide()
        self.lbl_value.show()
        self.btn_edit.setVisible(self._is_selected)
        self._apply_row_style()

        if self.current_field is not None:
            self.current_field.display_value = new_val
            self.current_field.is_overridden = True
            self.set_field(self.current_field)

        self.override_saved.emit(self.field_key, new_val)

    def _restore_extracted_value(self):
        if self.current_field is not None:
            self.current_field.display_value = self.current_field.extracted_value
            self.current_field.is_overridden = False
            self.set_field(self.current_field)
        self.override_saved.emit(self.field_key, None)

    def copy_value_to_clipboard(self):
        val = self.current_field.display_value if self.current_field else ""
        if not val:
            return
        QApplication.clipboard().setText(val)
        self.value_copied.emit(self.label_text, val)

    def eventFilter(self, obj, event):
        if obj in (self.lbl_name, self.lbl_value):
            if event.type() == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
                self.row_selected.emit(self)
            elif event.type() == QEvent.MouseButtonDblClick and event.button() == Qt.LeftButton:
                self.row_selected.emit(self)
                self.copy_value_to_clipboard()
                return True
        elif obj is self.edit_input:
            if event.type() == QEvent.KeyPress and event.key() == Qt.Key_Escape:
                self.cancel_inline_edit()
                return True
        return super().eventFilter(obj, event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.row_selected.emit(self)
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.row_selected.emit(self)
            self.copy_value_to_clipboard()
        super().mouseDoubleClickEvent(event)

    def _show_conflict_menu(self):
        if not self.current_field or not self.current_field.alternatives:
            return
        menu = QMenu(self)
        header = QAction("Valores divergentes encontrados — clique para aplicar:", self)
        header.setEnabled(False)
        menu.addAction(header)
        menu.addSeparator()

        for alt in self.current_field.alternatives:
            act = QAction(f"{alt.value}   ({alt.doc_type} — {alt.doc_name})", self)
            act.triggered.connect(lambda _checked=False, v=alt.value: self._apply_alternative(v))
            menu.addAction(act)

        menu.exec(QCursor.pos())

    def _apply_alternative(self, value: str):
        if self.current_field is not None:
            self.current_field.display_value = value
            self.current_field.is_overridden = True
            self.set_field(self.current_field)
        self.override_saved.emit(self.field_key, value)

    def _show_context_menu(self, pos):
        t = tokens()
        menu = QMenu(self)
        if self.current_field and self.current_field.display_value:
            act_copy = QAction(svg_icon("copy", t["fg_muted"], 14), f"Copiar {self.label_text}", self)
            act_copy.triggered.connect(self.copy_value_to_clipboard)
            menu.addAction(act_copy)

        act_edit = QAction(svg_icon("edit", t["fg_muted"], 14), f"Editar {self.label_text}", self)
        act_edit.triggered.connect(self.start_inline_edit)
        menu.addAction(act_edit)

        if self.current_field and self.current_field.is_overridden:
            menu.addSeparator()
            act_restore = QAction(svg_icon("refresh", t["primary"], 14), "Restaurar Valor Extraído Original", self)
            act_restore.triggered.connect(self._restore_extracted_value)
            menu.addAction(act_restore)

        menu.exec(self.mapToGlobal(pos))
