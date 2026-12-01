/* DocFiller v2.0 — Controlador Frontend (QWebChannel <-> Python) */

let backend = null;

const state = {
  page: "sessions",
  entityTab: "pessoas",
  sessions: [],
  activeSessionId: null,
  detail: null,
  activePersonId: null,
  activePropertyId: null,
  activeDoc: null,
  previewPage: 0,
  previewTotalPages: 0,
  previewZoom: 1.0,
  selectedFieldId: null,
  editingFieldId: null,
  uploadQueue: [],
};

// ── Inicialização da Ponte QWebChannel ──
function initBridge() {
  if (typeof qt === "undefined" || !qt.webChannelTransport) {
    console.error("QWebChannel transport não encontrado.");
    return;
  }
  new QWebChannel(qt.webChannelTransport, (channel) => {
    backend = channel.objects.backend;

    backend.upload_queue_updated.connect((jsonStr) => {
      state.uploadQueue = JSON.parse(jsonStr || "[]");
      renderUploadQueue();
    });

    backend.session_data_changed.connect((sid) => {
      loadSessions(state.activeSessionId || sid);
    });

    backend.ollama_status_changed.connect((jsonStr) => {
      renderOllamaStatus(JSON.parse(jsonStr || "{}"));
    });

    backend.toast_requested.connect((level, msg) => {
      showToast(msg, level);
    });

    if (backend.automation_status_changed) {
      backend.automation_status_changed.connect((jsonStr) => {
        onAutomationStatusChanged(JSON.parse(jsonStr || "{}"));
      });
    }
    if (backend.automation_log_added) {
      backend.automation_log_added.connect((jsonStr) => {
        appendAutoLog(JSON.parse(jsonStr || "{}"));
      });
    }
    if (backend.automation_scan_ready) {
      backend.automation_scan_ready.connect((jsonStr) => {
        onAutomationScanReady(JSON.parse(jsonStr || "{}"));
      });
    }
    if (backend.automation_fill_ready) {
      backend.automation_fill_ready.connect((jsonStr) => {
        onAutomationFillReady(JSON.parse(jsonStr || "{}"));
      });
    }
    if (backend.embedded_url_changed) {
      backend.embedded_url_changed.connect((urlStr) => {
        if (urlStr && urlStr !== "about:blank") {
          const inp = document.getElementById("auto-url-input");
          if (inp && document.activeElement !== inp) inp.value = urlStr;
        }
      });
    }
    if (backend.undo_state_changed) {
      backend.undo_state_changed.connect((canUndo, label) => {
        updateSessionUndoButton(Boolean(canUndo), label || "");
      });
    }

    loadSettings();
    loadSessions();
    loadAutomationProfiles();
    if (backend.get_undo_state) {
      backend.get_undo_state((uStr) => {
        const u = JSON.parse(uStr || "{}");
        updateSessionUndoButton(Boolean(u.can_undo), u.label || "");
      });
    }
    backend.get_upload_queue((qStr) => {
      state.uploadQueue = JSON.parse(qStr || "[]");
      renderUploadQueue();
    });
  });
}

window.addEventListener("DOMContentLoaded", () => {
  initBridge();
  initKeyboardShortcuts();
});

function initKeyboardShortcuts() {
  window.addEventListener("keydown", (e) => {
    if (e.ctrlKey && e.key.toLowerCase() === "b") {
      e.preventDefault();
      if (state.page === "sessions") toggleDrawer();
    } else if (e.ctrlKey && e.key.toLowerCase() === "f") {
      e.preventDefault();
      switchPage("sessions");
      const drawer = document.getElementById("sessions-drawer");
      if (drawer.classList.contains("hidden")) drawer.classList.remove("hidden");
      const input = document.getElementById("session-search");
      input.focus();
      input.select();
    } else if (e.ctrlKey && e.key.toLowerCase() === "o") {
      e.preventDefault();
      switchPage("upload");
      pickUploadFiles();
    } else if (e.ctrlKey && !e.shiftKey && e.key.toLowerCase() === "z") {
      const tag = (document.activeElement && document.activeElement.tagName || "").toUpperCase();
      if (state.page === "sessions" && tag !== "INPUT" && tag !== "TEXTAREA") {
        const btn = document.getElementById("btn-session-undo");
        if (btn && !btn.disabled) {
          e.preventDefault();
          undoSessionChange();
        }
      }
    } else if (e.key === "Escape") {
      closeModal();
      if (state.editingFieldId) {
        state.editingFieldId = null;
        renderSessionDetail();
      }
    }
  });
}

// ── Navegação e Tema ──
function switchPage(page) {
  state.page = page;
  ["sessions", "upload", "automation", "settings"].forEach((p) => {
    const pg = document.getElementById("page-" + p);
    const nv = document.getElementById("nav-" + p);
    if (pg) pg.classList.toggle("hidden", p !== page);
    if (nv) nv.classList.toggle("active", p === page);
  });
  if (page !== "automation" && backend && backend.hide_embedded_browser) {
    backend.hide_embedded_browser();
  }
  if (page === "upload") {
    syncUploadSessionSelect();
    initExplorerIfNeeded();
  }
  if (page === "automation") {
    syncAutomationSessionSelect();
    loadAutomationProfiles();
  }
  if (page === "settings") loadSettings();
}

function toggleTheme() {
  const html = document.documentElement;
  const next = html.getAttribute("data-theme") === "light" ? "dark" : "light";
  html.setAttribute("data-theme", next);
}

function toggleDrawer() {
  document.getElementById("sessions-drawer").classList.toggle("hidden");
}

function switchEntityTab(tab) {
  state.entityTab = tab;
  ["pessoas", "imoveis", "todos"].forEach((t) => {
    document.getElementById("view-" + t).classList.toggle("hidden", t !== tab);
    document.getElementById("tab-" + t).classList.toggle("active", t === tab);
  });
}

// ── Sessões ──
function loadSessions(preferredId = null) {
  if (!backend) return;
  const query = document.getElementById("session-search").value || "";
  backend.list_sessions(query, (jsonStr) => {
    state.sessions = JSON.parse(jsonStr || "[]");
    renderSessionsList();
    syncUploadSessionSelect();

    if (state.sessions.length === 0) {
      state.activeSessionId = null;
      state.detail = null;
      document.getElementById("active-session-title").textContent = "Nenhuma sessão encontrada";
      document.getElementById("active-session-pill").textContent = "0 documentos";
      return;
    }

    const target = preferredId || state.activeSessionId;
    const exists = state.sessions.find((s) => s.id === target);
    const chosenId = exists ? exists.id : state.sessions[0].id;
    selectSession(chosenId);
  });
}

function onSearchSessions() {
  loadSessions(state.activeSessionId);
}

function renderSessionsList() {
  const container = document.getElementById("sessions-list");
  container.innerHTML = "";
  state.sessions.forEach((s) => {
    const card = document.createElement("div");
    card.className = "session-card" + (s.id === state.activeSessionId ? " active" : "");
    card.onclick = () => selectSession(s.id);

    const titlePrefix = s.name.toLowerCase().startsWith("sessão " + s.seq_number)
      ? s.name
      : `#${s.seq_number} — ${s.name}`;

    card.innerHTML = `
      <div class="session-card-top">
        <span class="session-card-title" title="${escapeHtml(titlePrefix)}">${escapeHtml(titlePrefix)}</span>
        <span class="count-badge tabular">${s.doc_count}</span>
      </div>
      <div class="session-card-meta tabular">
        <span>Criação: ${escapeHtml(s.created_at)}</span>
        <span class="subtle">Alteração: ${escapeHtml(s.updated_at)}</span>
      </div>
    `;
    container.appendChild(card);
  });
}

function selectSession(sessionId) {
  if (!backend) return;
  state.activeSessionId = sessionId;
  renderSessionsList();
  backend.get_session_detail(sessionId, (jsonStr) => {
    const data = JSON.parse(jsonStr || "{}");
    if (data.error) return;
    state.detail = data;

    if (!data.persons.some((p) => p.id === state.activePersonId)) {
      state.activePersonId = data.persons.length ? data.persons[0].id : null;
    }
    if (!data.properties.some((pr) => pr.id === state.activePropertyId)) {
      state.activePropertyId = data.properties.length ? data.properties[0].id : null;
    }

    renderSessionDetail();

    // Carrega primeiro documento na prévia se o atual não pertencer mais à sessão
    const stillExists = state.activeDoc && data.documents.some((d) => d.id === state.activeDoc.id);
    if (stillExists) {
      const updatedDoc = data.documents.find((d) => d.id === state.activeDoc.id);
      openPreview(updatedDoc, false);
    } else if (data.documents.length > 0) {
      openPreview(data.documents[0], false);
    } else {
      clearPreview();
    }
  });
}

function renderSessionDetail() {
  const d = state.detail;
  if (!d) return;

  const s = d.session;
  const titlePrefix = s.name.toLowerCase().startsWith("sessão " + s.seq_number)
    ? s.name
    : `#${s.seq_number} — ${s.name}`;
  const docWord = s.doc_count === 1 ? "documento" : "documentos";

  document.getElementById("active-session-title").textContent = titlePrefix;
  document.getElementById("active-session-pill").textContent = `${s.doc_count} ${docWord}`;
  document.getElementById("footer-created").textContent = `Criação: ${s.created_at}`;
  document.getElementById("footer-updated").textContent = `Última alteração: ${s.updated_at}`;

  document.getElementById("tab-pessoas-label").textContent = `Pessoas (${d.persons.length})`;
  document.getElementById("tab-imoveis-label").textContent = `Imóveis (${d.properties.length})`;
  document.getElementById("tab-todos-label").textContent = `Todos os Documentos (${d.documents.length})`;

  renderPersonsTab(d.persons);
  renderPropertiesTab(d.properties);
  renderAllDocsTab(d.documents);
}

// ── Aba Pessoas ──
function renderPersonsTab(persons) {
  const chipsBox = document.getElementById("person-chips");
  const fieldsBox = document.getElementById("person-fields");
  const docsBox = document.getElementById("person-docs");
  const actionsBtn = document.getElementById("btn-person-actions");

  chipsBox.innerHTML = "";
  if (!persons.length) {
    actionsBtn.classList.add("hidden");
    chipsBox.innerHTML = `<span class="card-hint">Nenhuma pessoa reconhecida nesta sessão</span>`;
    fieldsBox.innerHTML = `<div class="empty-state">Envie documentos para reconhecer pessoas automaticamente</div>`;
    docsBox.innerHTML = `<div class="empty-state">Sem documentos vinculados</div>`;
    document.getElementById("person-docs-count").textContent = "0 documentos";
    return;
  }

  actionsBtn.classList.remove("hidden");
  persons.forEach((p) => {
    const isAct = p.id === state.activePersonId;
    const chip = document.createElement("button");
    chip.className = "entity-chip" + (isAct ? " active-person" : "");
    chip.onclick = () => {
      state.activePersonId = p.id;
      state.selectedFieldId = null;
      state.editingFieldId = null;
      renderPersonsTab(persons);
    };
    chip.oncontextmenu = (e) => {
      e.preventDefault();
      e.stopPropagation();
      state.activePersonId = p.id;
      renderPersonsTab(persons);
      openContextMenu(e.clientX, e.clientY, [
        { label: "Nova Pessoa", onClick: () => promptAddPerson() },
        { label: "Renomear ou Mesclar", onClick: () => openPersonActionsModal() },
        { sep: true },
        {
          label: "Excluir Pessoa",
          danger: true,
          onClick: () => {
            backend.delete_person(p.id, state.activeSessionId, () => {
              state.activePersonId = null;
              selectSession(state.activeSessionId);
              showToast("Pessoa excluída (Ctrl+Z para desfazer)", "info");
            });
          },
        },
      ]);
    };
    chip.innerHTML = `
      <span class="dot ${isAct ? "dot-primary" : "dot-muted"}"></span>
      <span>${escapeHtml(p.display_name)}</span>
      <span class="chip-role">${escapeHtml(p.role)}</span>
    `;
    chipsBox.appendChild(chip);
  });

  const active = persons.find((p) => p.id === state.activePersonId) || persons[0];
  renderFieldsList(fieldsBox, "PERSON", active.id, active.fields);

  const dw = active.documents.length === 1 ? "documento" : "documentos";
  document.getElementById("person-docs-count").textContent = `${active.documents.length} ${dw}`;
  renderEntityDocsList(docsBox, active.documents, true);
}

// ── Aba Imóveis ──
function renderPropertiesTab(properties) {
  const chipsBox = document.getElementById("property-chips");
  const fieldsBox = document.getElementById("property-fields");
  const docsBox = document.getElementById("property-docs");
  const actionsBtn = document.getElementById("btn-property-actions");

  chipsBox.innerHTML = "";
  if (!properties.length) {
    actionsBtn.classList.add("hidden");
    chipsBox.innerHTML = `<span class="card-hint">Nenhum imóvel reconhecido nesta sessão</span>`;
    fieldsBox.innerHTML = `<div class="empty-state">Envie uma Escritura, IPTU ou Certidão de Imóvel</div>`;
    docsBox.innerHTML = `<div class="empty-state">Sem documentos vinculados</div>`;
    document.getElementById("property-docs-count").textContent = "0 documentos";
    return;
  }

  actionsBtn.classList.remove("hidden");
  properties.forEach((pr) => {
    const isAct = pr.id === state.activePropertyId;
    const chip = document.createElement("button");
    chip.className = "entity-chip" + (isAct ? " active-property" : "");
    chip.onclick = () => {
      state.activePropertyId = pr.id;
      state.selectedFieldId = null;
      state.editingFieldId = null;
      renderPropertiesTab(properties);
    };
    chip.oncontextmenu = (e) => {
      e.preventDefault();
      e.stopPropagation();
      state.activePropertyId = pr.id;
      renderPropertiesTab(properties);
      openContextMenu(e.clientX, e.clientY, [
        { label: "Novo Imóvel", onClick: () => promptAddProperty() },
        { label: "Renomear ou Gerenciar", onClick: () => openPropertyActionsModal() },
        { sep: true },
        {
          label: "Excluir Imóvel",
          danger: true,
          onClick: () => {
            backend.delete_property(pr.id, state.activeSessionId, () => {
              state.activePropertyId = null;
              selectSession(state.activeSessionId);
              showToast("Imóvel excluído (Ctrl+Z para desfazer)", "info");
            });
          },
        },
      ]);
    };
    chip.innerHTML = `
      <span class="dot ${isAct ? "dot-warning" : "dot-muted"}"></span>
      <span>${escapeHtml(pr.label)}</span>
    `;
    chipsBox.appendChild(chip);
  });

  const active = properties.find((pr) => pr.id === state.activePropertyId) || properties[0];
  renderFieldsList(fieldsBox, "PROPERTY", active.id, active.fields);

  const dw = active.documents.length === 1 ? "documento" : "documentos";
  document.getElementById("property-docs-count").textContent = `${active.documents.length} ${dw}`;
  renderEntityDocsList(docsBox, active.documents, false);
}

// ── Renderização das Linhas de Atributos (Clique simples = seleciona + Editar; Duplo clique = copia) ──
function renderFieldsList(container, entityType, entityId, fields) {
  container.innerHTML = "";
  fields.forEach((f) => {
    // Bloco especial para "Nome dos Pais": exibe "Nome dos Pais" no topo e "Mãe:" / "Pai:" em linhas separadas abaixo
    if (entityType === "PERSON" && f.key === "nome_pais") {
      renderParentsGroup(container, entityId, f);
      return;
    }

    // Bloco especial para "Endereço" do Imóvel: separa Endereço Formal, Complemento e Bairro
    if (entityType === "PROPERTY" && f.key === "endereco_completo") {
      renderAddressGroup(container, entityId, f);
      return;
    }

    const fid = `${entityType}:${entityId}:${f.key}`;
    const isSel = state.selectedFieldId === fid;
    const isEd = state.editingFieldId === fid;

    const row = document.createElement("div");
    row.className = "field-row" + (isEd ? " editing" : isSel ? " selected" : "");

    const lbl = document.createElement("div");
    lbl.className = "field-label";
    lbl.textContent = f.label;
    row.appendChild(lbl);

    if (isEd) {
      const edWrap = document.createElement("div");
      edWrap.className = "inline-editor";
      const inp = document.createElement("input");
      inp.className = "input";
      inp.value = f.display_value || "";
      inp.placeholder = `Digite ${f.label}`;
      inp.onkeydown = (ev) => {
        if (ev.key === "Enter") saveFieldEdit(entityType, entityId, f.key, inp.value);
        if (ev.key === "Escape") {
          state.editingFieldId = null;
          renderSessionDetail();
        }
      };

      const btnSave = document.createElement("button");
      btnSave.className = "btn btn-primary";
      btnSave.style.height = "28px";
      btnSave.textContent = "Salvar";
      btnSave.onclick = (ev) => {
        ev.stopPropagation();
        saveFieldEdit(entityType, entityId, f.key, inp.value);
      };

      const btnCancel = document.createElement("button");
      btnCancel.className = "btn";
      btnCancel.style.height = "28px";
      btnCancel.textContent = "Cancelar";
      btnCancel.onclick = (ev) => {
        ev.stopPropagation();
        state.editingFieldId = null;
        renderSessionDetail();
      };

      edWrap.appendChild(inp);
      edWrap.appendChild(btnSave);
      edWrap.appendChild(btnCancel);
      row.appendChild(edWrap);
      setTimeout(() => { inp.focus(); inp.select(); }, 20);
    } else {
      row.onclick = () => {
        state.selectedFieldId = fid;
        renderSessionDetail();
      };
      row.ondblclick = () => {
        if (f.display_value && backend) {
          backend.copy_to_clipboard(f.display_value);
          showToast(`${f.label} copiado para a área de transferência`, "success");
        }
      };

      const val = document.createElement("div");
      val.className = "field-value tabular select-text" + (f.display_value ? "" : " empty");
      val.textContent = f.display_value || "Não encontrado";
      row.appendChild(val);

      const actions = document.createElement("div");
      actions.className = "field-actions";

      if (f.has_conflict && f.alternatives.length) {
        const cBtn = document.createElement("button");
        cBtn.className = "conflict-pill";
        cBtn.textContent = "Divergência";
        cBtn.onclick = (ev) => {
          ev.stopPropagation();
          openConflictModal(entityType, entityId, f);
        };
        actions.appendChild(cBtn);
      }

      if (f.is_overridden) {
        const badge = document.createElement("button");
        badge.className = "override-pill";
        badge.style.border = "none";
        badge.style.cursor = "pointer";
        badge.title = "Clique para restaurar o valor extraído original";
        badge.textContent = "Editado";
        badge.onclick = (ev) => {
          ev.stopPropagation();
          saveFieldEdit(entityType, entityId, f.key, "__RESTORE__");
        };
        actions.appendChild(badge);
      }

      const editBtn = document.createElement("button");
      editBtn.className = "edit-trigger";
      editBtn.textContent = "Editar";
      editBtn.onclick = (ev) => {
        ev.stopPropagation();
        state.selectedFieldId = fid;
        state.editingFieldId = fid;
        renderSessionDetail();
      };
      actions.appendChild(editBtn);

      row.appendChild(actions);
    }

    container.appendChild(row);
  });
}

function saveFieldEdit(entityType, entityId, fieldKey, value) {
  if (!backend) return;
  state.editingFieldId = null;
  backend.save_entity_override(entityType, entityId, fieldKey, value, state.activeSessionId || 0, () => {
    selectSession(state.activeSessionId);
    showToast(value === "__RESTORE__" ? "Valor extraído restaurado" : "Alteração salva manualmente", "success");
  });
}

function renderAddressGroup(container, propertyId, field) {
  const group = document.createElement("div");
  group.className = "parents-group";

  const header = document.createElement("div");
  header.className = "parents-group-header";

  const title = document.createElement("span");
  title.className = "field-label";
  title.textContent = "Endereço";
  header.appendChild(title);

  if (field.has_conflict && field.alternatives.length) {
    const cBtn = document.createElement("button");
    cBtn.className = "conflict-pill";
    cBtn.textContent = "Divergência";
    cBtn.onclick = (ev) => {
      ev.stopPropagation();
      openConflictModal("PROPERTY", propertyId, field);
    };
    header.appendChild(cBtn);
  }
  group.appendChild(header);

  const subItems = [
    { key: "endereco_logradouro", label: "Logradouro:", toastLabel: "Endereço Formal", value: field.logradouro || "", overridden: !!field.logradouro_overridden },
    { key: "endereco_complemento", label: "Complemento:", toastLabel: "Complemento", value: field.complemento || "", overridden: !!field.complemento_overridden },
    { key: "endereco_bairro", label: "Bairro:", toastLabel: "Bairro", value: field.bairro || "", overridden: !!field.bairro_overridden },
  ];

  subItems.forEach((sub) => {
    const fid = `PROPERTY:${propertyId}:${sub.key}`;
    const isSel = state.selectedFieldId === fid;
    const isEd = state.editingFieldId === fid;

    const row = document.createElement("div");
    row.className = "parents-subrow" + (isEd ? " editing" : isSel ? " selected" : "");

    const lbl = document.createElement("div");
    lbl.className = "parents-sublabel";
    lbl.style.width = "92px";
    lbl.textContent = sub.label;
    row.appendChild(lbl);

    if (isEd) {
      const edWrap = document.createElement("div");
      edWrap.className = "inline-editor";
      const inp = document.createElement("input");
      inp.className = "input";
      inp.value = sub.value;
      inp.placeholder = `Digite ${sub.toastLabel}`;
      inp.onkeydown = (ev) => {
        if (ev.key === "Enter") saveFieldEdit("PROPERTY", propertyId, sub.key, inp.value);
        if (ev.key === "Escape") {
          state.editingFieldId = null;
          renderSessionDetail();
        }
      };

      const btnSave = document.createElement("button");
      btnSave.className = "btn btn-primary";
      btnSave.style.height = "26px";
      btnSave.textContent = "Salvar";
      btnSave.onclick = (ev) => {
        ev.stopPropagation();
        saveFieldEdit("PROPERTY", propertyId, sub.key, inp.value);
      };

      const btnCancel = document.createElement("button");
      btnCancel.className = "btn";
      btnCancel.style.height = "26px";
      btnCancel.textContent = "Cancelar";
      btnCancel.onclick = (ev) => {
        ev.stopPropagation();
        state.editingFieldId = null;
        renderSessionDetail();
      };

      edWrap.appendChild(inp);
      edWrap.appendChild(btnSave);
      edWrap.appendChild(btnCancel);
      row.appendChild(edWrap);
      setTimeout(() => { inp.focus(); inp.select(); }, 20);
    } else {
      row.onclick = () => {
        state.selectedFieldId = fid;
        renderSessionDetail();
      };
      row.ondblclick = () => {
        if (sub.value && backend) {
          backend.copy_to_clipboard(sub.value);
          showToast(`${sub.toastLabel} copiado para a área de transferência`, "success");
        }
      };

      const val = document.createElement("div");
      val.className = "field-value select-text" + (sub.value ? "" : " empty");
      val.textContent = sub.value || "Não encontrado";
      row.appendChild(val);

      const actions = document.createElement("div");
      actions.className = "field-actions";

      if (sub.overridden) {
        const badge = document.createElement("button");
        badge.className = "override-pill";
        badge.style.border = "none";
        badge.style.cursor = "pointer";
        badge.title = "Clique para restaurar o valor extraído original";
        badge.textContent = "Editado";
        badge.onclick = (ev) => {
          ev.stopPropagation();
          saveFieldEdit("PROPERTY", propertyId, sub.key, "__RESTORE__");
        };
        actions.appendChild(badge);
      }

      const editBtn = document.createElement("button");
      editBtn.className = "edit-trigger";
      editBtn.textContent = "Editar";
      editBtn.onclick = (ev) => {
        ev.stopPropagation();
        state.selectedFieldId = fid;
        state.editingFieldId = fid;
        renderSessionDetail();
      };
      actions.appendChild(editBtn);

      row.appendChild(actions);
    }

    group.appendChild(row);
  });

  container.appendChild(group);
}

function renderParentsGroup(container, personId, field) {
  const group = document.createElement("div");
  group.className = "parents-group";

  const header = document.createElement("div");
  header.className = "parents-group-header";

  const title = document.createElement("span");
  title.className = "field-label";
  title.textContent = field.label;
  header.appendChild(title);

  if (field.has_conflict && field.alternatives.length) {
    const cBtn = document.createElement("button");
    cBtn.className = "conflict-pill";
    cBtn.textContent = "Divergência";
    cBtn.onclick = (ev) => {
      ev.stopPropagation();
      openConflictModal("PERSON", personId, field);
    };
    header.appendChild(cBtn);
  }
  group.appendChild(header);

  const subItems = [
    { key: "nome_mae", label: "Mãe:", toastLabel: "Nome da Mãe", value: field.mae || "", overridden: !!field.mae_overridden },
    { key: "nome_pai", label: "Pai:", toastLabel: "Nome do Pai", value: field.pai || "", overridden: !!field.pai_overridden },
  ];

  subItems.forEach((sub) => {
    const fid = `PERSON:${personId}:${sub.key}`;
    const isSel = state.selectedFieldId === fid;
    const isEd = state.editingFieldId === fid;

    const row = document.createElement("div");
    row.className = "parents-subrow" + (isEd ? " editing" : isSel ? " selected" : "");

    const lbl = document.createElement("div");
    lbl.className = "parents-sublabel";
    lbl.textContent = sub.label;
    row.appendChild(lbl);

    if (isEd) {
      const edWrap = document.createElement("div");
      edWrap.className = "inline-editor";
      const inp = document.createElement("input");
      inp.className = "input";
      inp.value = sub.value;
      inp.placeholder = `Digite ${sub.toastLabel}`;
      inp.onkeydown = (ev) => {
        if (ev.key === "Enter") saveFieldEdit("PERSON", personId, sub.key, inp.value);
        if (ev.key === "Escape") {
          state.editingFieldId = null;
          renderSessionDetail();
        }
      };

      const btnSave = document.createElement("button");
      btnSave.className = "btn btn-primary";
      btnSave.style.height = "26px";
      btnSave.textContent = "Salvar";
      btnSave.onclick = (ev) => {
        ev.stopPropagation();
        saveFieldEdit("PERSON", personId, sub.key, inp.value);
      };

      const btnCancel = document.createElement("button");
      btnCancel.className = "btn";
      btnCancel.style.height = "26px";
      btnCancel.textContent = "Cancelar";
      btnCancel.onclick = (ev) => {
        ev.stopPropagation();
        state.editingFieldId = null;
        renderSessionDetail();
      };

      edWrap.appendChild(inp);
      edWrap.appendChild(btnSave);
      edWrap.appendChild(btnCancel);
      row.appendChild(edWrap);
      setTimeout(() => { inp.focus(); inp.select(); }, 20);
    } else {
      row.onclick = () => {
        state.selectedFieldId = fid;
        renderSessionDetail();
      };
      row.ondblclick = () => {
        if (sub.value && backend) {
          backend.copy_to_clipboard(sub.value);
          showToast(`${sub.toastLabel} copiado para a área de transferência`, "success");
        }
      };

      const val = document.createElement("div");
      val.className = "field-value select-text" + (sub.value ? "" : " empty");
      val.textContent = sub.value || "Não encontrado";
      row.appendChild(val);

      const actions = document.createElement("div");
      actions.className = "field-actions";

      if (sub.overridden) {
        const badge = document.createElement("button");
        badge.className = "override-pill";
        badge.style.border = "none";
        badge.style.cursor = "pointer";
        badge.title = "Clique para restaurar o valor extraído original";
        badge.textContent = "Editado";
        badge.onclick = (ev) => {
          ev.stopPropagation();
          saveFieldEdit("PERSON", personId, sub.key, "__RESTORE__");
        };
        actions.appendChild(badge);
      }

      const editBtn = document.createElement("button");
      editBtn.className = "edit-trigger";
      editBtn.textContent = "Editar";
      editBtn.onclick = (ev) => {
        ev.stopPropagation();
        state.selectedFieldId = fid;
        state.editingFieldId = fid;
        renderSessionDetail();
      };
      actions.appendChild(editBtn);

      row.appendChild(actions);
    }

    group.appendChild(row);
  });

  container.appendChild(group);
}

function openConflictModal(entityType, entityId, field) {
  const body = document.createElement("div");
  body.style.display = "flex";
  body.style.flexDirection = "column";
  body.style.gap = "8px";
  body.innerHTML = `<p>Documentos diferentes informaram valores distintos para <strong>${escapeHtml(field.label)}</strong>. Clique no valor correto:</p>`;

  field.alternatives.forEach((alt) => {
    const b = document.createElement("button");
    b.className = "btn";
    b.style.justifyContent = "space-between";
    b.style.height = "auto";
    b.style.padding = "8px 10px";
    b.innerHTML = `<span style="font-weight:600">${escapeHtml(alt.value)}</span><span class="card-hint">${escapeHtml(alt.doc_type)}</span>`;
    b.onclick = () => {
      closeModal();
      saveFieldEdit(entityType, entityId, field.key, alt.value);
    };
    body.appendChild(b);
  });

  openModal(`Resolver Divergência — ${field.label}`, body, [
    { label: "Fechar", onClick: closeModal },
  ]);
}

// ── Listas de Documentos ──
function renderEntityDocsList(container, docs, allowReassign) {
  container.innerHTML = "";
  if (!docs.length) {
    container.innerHTML = `<div class="empty-state">Nenhum documento vinculado</div>`;
    return;
  }
  docs.forEach((doc) => {
    const isAct = state.activeDoc && state.activeDoc.id === doc.id;
    const row = document.createElement("div");
    row.className = "doc-row" + (isAct ? " active" : "");
    row.onclick = () => openPreview(doc, true);

    row.innerHTML = `
      <div class="doc-row-main">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
          <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/>
        </svg>
        <div style="min-width:0;flex:1;">
          <div class="doc-type-text">${escapeHtml(doc.type_label)}</div>
          <div class="doc-sub-text">${escapeHtml(doc.original_filename)}</div>
        </div>
      </div>
      <div style="display:flex;gap:6px;flex-shrink:0;">
        ${allowReassign && state.detail && state.detail.persons.length >= 2 ? `<button class="btn" style="height:26px;font-size:11px;" onclick="event.stopPropagation(); promptReassignDoc(${doc.id})">Reatribuir</button>` : ""}
        <button class="btn btn-danger" style="height:26px;font-size:11px;" onclick="event.stopPropagation(); confirmDeleteDoc(${doc.id})">Excluir</button>
      </div>
    `;
    container.appendChild(row);
  });
}

function renderAllDocsTab(docs) {
  const dw = docs.length === 1 ? "documento" : "documentos";
  document.getElementById("all-docs-count").textContent = `${docs.length} ${dw}`;
  const box = document.getElementById("all-docs-list");
  box.innerHTML = "";
  if (!docs.length) {
    box.innerHTML = `<div class="empty-state">Nenhum documento anexado nesta sessão</div>`;
    return;
  }
  docs.forEach((doc) => {
    const isAct = state.activeDoc && state.activeDoc.id === doc.id;
    const row = document.createElement("div");
    row.className = "doc-row" + (isAct ? " active" : "");
    row.onclick = () => openPreview(doc, true);
    row.innerHTML = `
      <div class="doc-row-main">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
          <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/>
        </svg>
        <div style="min-width:0;flex:1;">
          <div class="doc-type-text">${escapeHtml(doc.type_label)}</div>
          <div class="doc-sub-text">${escapeHtml(doc.original_filename)} — Vinculado a ${escapeHtml(doc.linked_to)}</div>
        </div>
      </div>
      <div style="display:flex;gap:6px;flex-shrink:0;">
        <button class="btn btn-danger" style="height:26px;font-size:11px;" onclick="event.stopPropagation(); confirmDeleteDoc(${doc.id})">Excluir</button>
      </div>
    `;
    box.appendChild(row);
  });
}

// ── Prévia PyMuPDF ──
function openPreview(doc, resetZoom = true) {
  state.activeDoc = doc;
  state.previewPage = 0;
  if (resetZoom) state.previewZoom = 1.0;
  document.getElementById("preview-filename").textContent = doc.original_filename || "Documento";
  renderPreview();
  if (state.detail) {
    renderPersonsTab(state.detail.persons);
    renderPropertiesTab(state.detail.properties);
    renderAllDocsTab(state.detail.documents);
  }
}

function clearPreview() {
  state.activeDoc = null;
  state.previewPage = 0;
  state.previewTotalPages = 0;
  document.getElementById("preview-filename").textContent = "Nenhum documento selecionado";
  document.getElementById("preview-pages").textContent = "Página 0 de 0";
  document.getElementById("preview-zoom").textContent = "100%";
  document.getElementById("preview-canvas").innerHTML = `<div class="empty-state">Selecione um documento à esquerda para visualizar a prévia</div>`;
}

function renderPreview() {
  if (!backend || !state.activeDoc) return;
  document.getElementById("preview-zoom").textContent = `${Math.round(state.previewZoom * 100)}%`;
  backend.render_preview_page(state.activeDoc.saved_file_path, state.previewPage, state.previewZoom, (jsonStr) => {
    const res = JSON.parse(jsonStr || "{}");
    const canvas = document.getElementById("preview-canvas");
    if (!res.ok) {
      canvas.innerHTML = `<div class="empty-state">${escapeHtml(res.error || "Falha ao carregar prévia")}</div>`;
      return;
    }
    state.previewPage = res.page_index;
    state.previewTotalPages = res.total_pages;
    document.getElementById("preview-pages").textContent = `Página ${res.page_index + 1} de ${res.total_pages}`;
    document.getElementById("btn-prev-page").disabled = res.page_index <= 0;
    document.getElementById("btn-next-page").disabled = res.page_index >= res.total_pages - 1;
    const pct = Math.round(state.previewZoom * 100);
    canvas.innerHTML = "";
    const img = document.createElement("img");
    img.className = "preview-img";
    img.src = res.data_url;
    img.alt = "Prévia do documento";
    img.style.width = `${pct}%`;
    if (pct > 100) {
      img.style.maxWidth = "none";
      canvas.style.justifyContent = "flex-start";
    } else {
      img.style.maxWidth = "100%";
      canvas.style.justifyContent = "center";
    }
    canvas.appendChild(img);
  });
}

function changeZoom(delta) {
  if (!state.activeDoc) return;
  state.previewZoom = Math.max(0.6, Math.min(2.4, Math.round((state.previewZoom + delta) * 10) / 10));
  renderPreview();
}

function changePage(delta) {
  if (!state.activeDoc) return;
  const next = state.previewPage + delta;
  if (next >= 0 && next < state.previewTotalPages) {
    state.previewPage = next;
    renderPreview();
  }
}

function openCurrentExternal() {
  if (backend && state.activeDoc) {
    backend.open_external_file(state.activeDoc.saved_file_path);
  }
}

// ── Upload de Documentos ──
function syncUploadSessionSelect() {
  const sel = document.getElementById("upload-session-select");
  if (!sel) return;
  sel.innerHTML = "";
  state.sessions.forEach((s) => {
    const opt = document.createElement("option");
    const dw = s.doc_count === 1 ? "documento" : "documentos";
    opt.value = String(s.id);
    opt.textContent = `#${s.seq_number} — ${s.name} (${s.doc_count} ${dw})`;
    if (s.id === state.activeSessionId) opt.selected = true;
    sel.appendChild(opt);
  });
}

function getUploadSessionId() {
  const sel = document.getElementById("upload-session-select");
  return sel && sel.value ? parseInt(sel.value, 10) : (state.activeSessionId || 0);
}

function getUploadReadingMode() {
  const el = document.getElementById("upload-reading-mode");
  return (el && el.value) ? el.value : "auto";
}

function resumeActiveSession() {
  switchPage("upload");
  syncUploadSessionSelect();
}

function pickUploadFiles() {
  if (!backend) return;
  backend.pick_and_enqueue_files(getUploadSessionId(), getUploadReadingMode(), (qStr) => {
    state.uploadQueue = JSON.parse(qStr || "[]");
    renderUploadQueue();
  });
}

function clearUploadQueue() {
  if (backend) backend.clear_upload_queue();
}

function renderUploadQueue() {
  const box = document.getElementById("upload-queue");
  if (!box) return;
  if (!state.uploadQueue.length) {
    box.innerHTML = `<div class="card empty-state">Nenhum arquivo na fila no momento</div>`;
    return;
  }
  box.innerHTML = "";
  state.uploadQueue.forEach((j) => {
    const card = document.createElement("div");
    card.className = "queue-card " + j.status;

    let iconSvg = `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/></svg>`;
    let badgeText = "Na fila";
    if (j.status === "processing") {
      iconSvg = `<svg class="spin" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 12a9 9 0 1 1-6.219-8.56"/></svg>`;
      badgeText = `${j.percent}%`;
    } else if (j.status === "done") {
      iconSvg = `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><polyline points="20 6 9 17 4 12"/></svg>`;
      badgeText = "Concluído";
    } else if (j.status === "error") {
      iconSvg = `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/></svg>`;
      badgeText = "Falha";
    }

    card.innerHTML = `
      <div class="queue-top">
        <div class="queue-left">
          <div class="queue-icon ${j.status}">${iconSvg}</div>
          <div style="min-width:0;flex:1;">
            <div class="doc-type-text">${escapeHtml(j.filename)}</div>
            <div class="doc-sub-text">${escapeHtml(j.size_str)} — ${escapeHtml(j.detail)}</div>
          </div>
        </div>
        <span class="pill tabular">${badgeText}</span>
      </div>
      ${j.status === "processing" ? `<div class="progress-track"><div class="progress-fill" style="width:${j.percent}%"></div></div>` : ""}
    `;
    box.appendChild(card);
  });
}

// ── Configurações Locais ──
function loadSettings() {
  if (!backend) return;
  backend.get_settings((jsonStr) => {
    const cfg = JSON.parse(jsonStr || "{}");
    document.getElementById("cfg-ollama-url").value = cfg.ollama_base_url || "http://127.0.0.1:11434";
    const modSel = document.getElementById("cfg-ollama-model");
    if (cfg.ollama_model && !Array.from(modSel.options).some((o) => o.value === cfg.ollama_model)) {
      const opt = document.createElement("option");
      opt.value = cfg.ollama_model;
      opt.textContent = cfg.ollama_model;
      modSel.appendChild(opt);
    }
    modSel.value = cfg.ollama_model || "qwen2.5:7b-instruct";
    const reqName = document.getElementById("cfg-req-name");
    const reqCpf = document.getElementById("cfg-req-cpf");
    const reqEmail = document.getElementById("cfg-req-email");
    const reqPhone = document.getElementById("cfg-req-phone");
    if (reqName) reqName.value = cfg.requester_name || "";
    if (reqCpf) reqCpf.value = cfg.requester_cpf || "";
    if (reqEmail) reqEmail.value = cfg.requester_email || "";
    if (reqPhone) reqPhone.value = cfg.requester_phone || "";
    document.getElementById("cfg-routing-mode").value = cfg.routing_mode || "hybrid";

    const ocrTitle = document.getElementById("cfg-ocr-title");
    if (cfg.rapidocr_available && cfg.rapidocr_latin) {
      ocrTitle.textContent = "RapidOCR ONNX (Modelo Latino PP-OCRv5) Ativo";
    } else if (cfg.rapidocr_available) {
      ocrTitle.textContent = "RapidOCR ONNX Ativo";
    } else {
      ocrTitle.textContent = "RapidOCR Indisponível";
    }
    refreshLocalRequirements();
  });
}

function refreshLocalRequirements() {
  if (!backend || !backend.get_local_requirements_status) return;
  backend.get_local_requirements_status((jsonStr) => {
    const st = JSON.parse(jsonStr || "{}");
    const box = document.getElementById("local-reqs-list");
    if (!box) return;
    const row = (label, ok, detail) =>
      `<div style="display:flex;align-items:center;justify-content:space-between;gap:12px;">
        <span><strong>${esc(label)}</strong> — <span style="color:var(--fg-muted);">${esc(detail)}</span></span>
        <span class="pill" style="color:${ok ? "var(--success)" : "var(--warning)"};">${ok ? "Instalado" : "Opcional / Pendente"}</span>
      </div>`;

    box.innerHTML = [
      row("Servidor Ollama", st.ollama_installed, st.ollama_running ? "Instalado e em execução" : (st.ollama_installed ? "Instalado (inicia automaticamente ao extrair)" : "Necessário para escrituras longas e manuscritos")),
      row(`Modelo de Texto (${st.text_model || "qwen2.5:7b-instruct"})`, st.text_model_installed, "Escrituras, matrículas complexas e contratos (~4,7 GB)"),
      row(`Modelo de Visão (${st.vision_model || "qwen2.5vl:7b"})`, st.vision_model_installed, "Leitura de documentos escritos à mão (~6,0 GB)"),
      row("Google Chrome", st.chrome_installed, "Usado apenas pelos portais pagos com login ou certificado (Chrome Dedicado)"),
    ].join("");
  });
}

function openOllamaDownloadPage() {
  if (backend && backend.open_external_url) {
    backend.open_external_url("https://ollama.com/download");
  }
}

function downloadOllamaModelsNow() {
  if (backend && backend.run_ollama_pull_terminal) {
    backend.run_ollama_pull_terminal(() => {});
  }
}

function saveSettingsNow() {
  if (!backend) return;
  backend.save_settings(
    document.getElementById("cfg-ollama-url").value,
    document.getElementById("cfg-ollama-model").value,
    document.getElementById("cfg-routing-mode").value
  );
}

function saveRequesterSettingsNow() {
  if (!backend || !backend.save_requester_settings) return;
  backend.save_requester_settings(
    (document.getElementById("cfg-req-name")?.value || "").trim(),
    (document.getElementById("cfg-req-cpf")?.value || "").trim(),
    (document.getElementById("cfg-req-email")?.value || "").trim(),
    (document.getElementById("cfg-req-phone")?.value || "").trim(),
    () => {}
  );
}

function checkOllamaHardware() {
  if (!backend) return;
  document.getElementById("btn-check-ollama").disabled = true;
  document.getElementById("ollama-hw-title").textContent = "Consultando Servidor Ollama e Hardware";
  document.getElementById("ollama-hw-body").textContent = "Verificando modelos instalados e alocação de VRAM";
  backend.check_ollama_hardware();
}

function renderOllamaStatus(info) {
  document.getElementById("btn-check-ollama").disabled = false;
  const titleEl = document.getElementById("ollama-hw-title");
  const bodyEl = document.getElementById("ollama-hw-body");

  if (!info.online) {
    titleEl.textContent = "Servidor Ollama Desconectado";
    bodyEl.textContent = info.error_message || "Verifique se o Ollama está em execução.";
    showToast("Ollama desconectado", "error");
    return;
  }

  const modSel = document.getElementById("cfg-ollama-model");
  (info.installed_models || []).forEach((m) => {
    if (!Array.from(modSel.options).some((o) => o.value === m)) {
      const opt = document.createElement("option");
      opt.value = m;
      opt.textContent = `${m} (Instalado Localmente)`;
      modSel.appendChild(opt);
    }
  });

  if (info.running_model) {
    titleEl.textContent = info.using_gpu
      ? `Ollama Online — GPU Ativa (${info.vram_gb.toFixed(2)} GB VRAM / ${Math.round(info.vram_percent)}%)`
      : `Ollama Online — Processador Ativo (RAM: ${info.total_size_gb.toFixed(2)} GB)`;
  } else {
    titleEl.textContent = "Ollama Online (Nenhum Modelo Carregado no Momento)";
  }
  const listStr = (info.installed_models || []).join(", ") || "Nenhum modelo baixado";
  bodyEl.textContent = `Modelos disponíveis no disco: ${listStr}`;
  showToast(titleEl.textContent, "success");
}

// ── Modais de Gestão (Sessão / Pessoa / Imóvel / Documento) ──
function promptCreateSession(stayOnUpload = false) {
  const inp = document.createElement("input");
  inp.className = "input";
  inp.placeholder = "Nome da nova sessão";
  openModal("Nova Sessão", inp, [
    { label: "Cancelar", onClick: closeModal },
    {
      label: "Criar Sessão",
      primary: true,
      onClick: () => {
        const name = inp.value.trim();
        closeModal();
        backend.create_session(name, (jsonStr) => {
          const created = JSON.parse(jsonStr || "{}");
          loadSessions(created.id);
          if (stayOnUpload) setTimeout(syncUploadSessionSelect, 150);
          showToast("Sessão criada com sucesso", "success");
        });
      },
    },
  ]);
  setTimeout(() => inp.focus(), 30);
}

function promptRenameSession() {
  if (!state.detail) return;
  const inp = document.createElement("input");
  inp.className = "input";
  inp.value = state.detail.session.name;
  openModal("Renomear Sessão", inp, [
    { label: "Cancelar", onClick: closeModal },
    {
      label: "Salvar",
      primary: true,
      onClick: () => {
        if (!inp.value.trim()) return;
        closeModal();
        backend.rename_session(state.activeSessionId, inp.value.trim(), () => {
          loadSessions(state.activeSessionId);
          showToast("Sessão renomeada", "success");
        });
      },
    },
  ]);
  setTimeout(() => { inp.focus(); inp.select(); }, 30);
}

function confirmDeleteSession() {
  if (!state.detail) return;
  const p = document.createElement("p");
  p.textContent = `Deseja excluir permanentemente "${state.detail.session.name}" e todos os documentos vinculados?`;
  openModal("Excluir Sessão", p, [
    { label: "Cancelar", onClick: closeModal },
    {
      label: "Excluir",
      danger: true,
      onClick: () => {
        const sid = state.activeSessionId;
        closeModal();
        backend.delete_session(sid, () => {
          state.activeSessionId = null;
          loadSessions();
          showToast("Sessão excluída", "info");
        });
      },
    },
  ]);
}

function promptAddPerson() {
  if (!state.activeSessionId) return;
  const inp = document.createElement("input");
  inp.className = "input";
  inp.placeholder = "Nome completo da pessoa";
  openModal("Nova Pessoa", inp, [
    { label: "Cancelar", onClick: closeModal },
    {
      label: "Adicionar",
      primary: true,
      onClick: () => {
        if (!inp.value.trim()) return;
        closeModal();
        backend.create_person(state.activeSessionId, inp.value.trim(), (pid) => {
          state.activePersonId = pid;
          selectSession(state.activeSessionId);
          showToast("Pessoa adicionada", "success");
        });
      },
    },
  ]);
  setTimeout(() => inp.focus(), 30);
}

function openPersonActionsModal() {
  if (!state.detail || !state.activePersonId) return;
  const cur = state.detail.persons.find((p) => p.id === state.activePersonId);
  if (!cur) return;

  const wrap = document.createElement("div");
  wrap.style.display = "flex";
  wrap.style.flexDirection = "column";
  wrap.style.gap = "10px";

  const inp = document.createElement("input");
  inp.className = "input";
  inp.value = cur.display_name;
  wrap.appendChild(inp);

  const others = state.detail.persons.filter((p) => p.id !== cur.id);
  let mergeSel = null;
  if (others.length) {
    const lbl = document.createElement("label");
    lbl.textContent = "Ou mesclar documentos desta pessoa com:";
    wrap.appendChild(lbl);
    mergeSel = document.createElement("select");
    mergeSel.className = "select";
    mergeSel.innerHTML = `<option value="">Não mesclar</option>` + others.map((o) => `<option value="${o.id}">${escapeHtml(o.display_name)}</option>`).join("");
    wrap.appendChild(mergeSel);
  }

  openModal("Gerenciar Pessoa", wrap, [
    {
      label: "Excluir Pessoa",
      danger: true,
      onClick: () => {
        closeModal();
        backend.delete_person(cur.id, state.activeSessionId, () => {
          state.activePersonId = null;
          selectSession(state.activeSessionId);
          showToast("Pessoa removida da sessão", "info");
        });
      },
    },
    { label: "Cancelar", onClick: closeModal },
    {
      label: "Aplicar",
      primary: true,
      onClick: () => {
        const targetMerge = mergeSel && mergeSel.value ? parseInt(mergeSel.value, 10) : null;
        const newName = inp.value.trim();
        closeModal();
        if (targetMerge) {
          backend.merge_persons(targetMerge, cur.id, state.activeSessionId, () => {
            state.activePersonId = targetMerge;
            selectSession(state.activeSessionId);
            showToast("Pessoas mescladas com sucesso", "success");
          });
        } else if (newName && newName !== cur.display_name) {
          backend.rename_person(cur.id, newName, state.activeSessionId, () => {
            selectSession(state.activeSessionId);
            showToast("Pessoa renomeada", "success");
          });
        }
      },
    },
  ]);
}

function openPropertyActionsModal() {
  if (!state.detail || !state.activePropertyId) return;
  const cur = state.detail.properties.find((p) => p.id === state.activePropertyId);
  if (!cur) return;

  const inp = document.createElement("input");
  inp.className = "input";
  inp.value = cur.label;

  openModal("Gerenciar Imóvel", inp, [
    {
      label: "Excluir Imóvel",
      danger: true,
      onClick: () => {
        closeModal();
        backend.delete_property(cur.id, state.activeSessionId, () => {
          state.activePropertyId = null;
          selectSession(state.activeSessionId);
          showToast("Imóvel removido da sessão", "info");
        });
      },
    },
    { label: "Cancelar", onClick: closeModal },
    {
      label: "Salvar Rótulo",
      primary: true,
      onClick: () => {
        if (!inp.value.trim()) return;
        closeModal();
        backend.rename_property(cur.id, inp.value.trim(), state.activeSessionId, () => {
          selectSession(state.activeSessionId);
          showToast("Imóvel renomeado", "success");
        });
      },
    },
  ]);
}

function promptReassignDoc(docId) {
  if (!state.detail || !state.detail.persons.length) return;
  const sel = document.createElement("select");
  sel.className = "select";
  sel.innerHTML = state.detail.persons.map((p) => `<option value="${p.id}">${escapeHtml(p.display_name)}</option>`).join("");

  openModal("Reatribuir Documento", sel, [
    { label: "Cancelar", onClick: closeModal },
    {
      label: "Vincular",
      primary: true,
      onClick: () => {
        const pid = parseInt(sel.value, 10);
        closeModal();
        backend.reassign_document(docId, pid, state.activeSessionId, () => {
          selectSession(state.activeSessionId);
          showToast("Documento reatribuído", "success");
        });
      },
    },
  ]);
}

function confirmDeleteDoc(docId) {
  const p = document.createElement("p");
  p.textContent = "Deseja excluir permanentemente este documento da sessão?";
  openModal("Excluir Documento", p, [
    { label: "Cancelar", onClick: closeModal },
    {
      label: "Excluir",
      danger: true,
      onClick: () => {
        closeModal();
        backend.delete_document(docId, state.activeSessionId, () => {
          loadSessions(state.activeSessionId);
          showToast("Documento excluído", "info");
        });
      },
    },
  ]);
}

// ── Utilitários de Modal, Toast e Escape ──
function openModal(title, bodyNode, buttons) {
  document.getElementById("modal-title").textContent = title;
  const body = document.getElementById("modal-body");
  body.innerHTML = "";
  if (typeof bodyNode === "string") {
    body.innerHTML = bodyNode;
  } else if (bodyNode) {
    body.appendChild(bodyNode);
  }
  const actions = document.getElementById("modal-actions");
  actions.innerHTML = "";
  buttons.forEach((b) => {
    const btn = document.createElement("button");
    btn.className = b.cls || ("btn" + (b.primary ? " btn-primary" : "") + (b.danger ? " btn-danger" : ""));
    btn.textContent = b.label;
    btn.onclick = b.onClick;
    actions.appendChild(btn);
  });
  document.getElementById("modal-backdrop").classList.remove("hidden");
}

function closeModal() {
  document.getElementById("modal-backdrop").classList.add("hidden");
}

let toastTimer = null;
function showToast(msg, level = "success") {
  const el = document.getElementById("toast");
  const dot = document.getElementById("toast-dot");
  document.getElementById("toast-msg").textContent = msg;
  dot.className = "dot " + (level === "error" ? "dot-warning" : level === "info" ? "dot-primary" : "dot-success");
  el.classList.remove("hidden");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.add("hidden"), 3000);
}

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

const esc = escapeHtml;

// Hook chamado pelo Python quando o usuário arrasta arquivos do Windows Explorer sobre a janela
window.onNativeFilesDropped = function (filePaths) {
  switchPage("upload");
  if (backend && Array.isArray(filePaths) && filePaths.length) {
    // O próprio Python já enfileira via bridge.enqueue_local_paths
  }
};

// ── Módulo de Automação de Preenchimento Web (Motor Duplo) ──
const autoState = {
  profiles: [],
  selectedProfileIds: [],
  tjrjQueueItems: {},   // id_virtual -> { profileId, name, comarca, certLabel }
  completedProfileIds: new Set(),
  queueIndex: -1,
  payloadValues: {},
  availableKeys: {},
  scannedFields: [],
  currentUrl: "",
  currentTitle: "",
  activeEngine: "embedded",
  logs: [],
};

function syncAutomationSessionSelect() {
  const sel = document.getElementById("auto-session-select");
  if (!sel) return;
  const prev = sel.value || (state.activeSessionId ? String(state.activeSessionId) : "");
  sel.innerHTML = "";
  (state.sessions || []).forEach((s) => {
    const opt = document.createElement("option");
    opt.value = String(s.id);
    opt.textContent = s.name;
    sel.appendChild(opt);
  });
  if (prev && Array.from(sel.options).some((o) => o.value === prev)) {
    sel.value = prev;
  } else if (sel.options.length > 0) {
    sel.selectedIndex = 0;
  }
  onAutoSessionChange();
}

function onAutoSessionChange() {
  const sel = document.getElementById("auto-session-select");
  if (!sel || !sel.value || !backend) return;
  const sid = parseInt(sel.value, 10);
  backend.get_session_detail(sid, (jsonStr) => {
    const detail = JSON.parse(jsonStr || "{}");
    const pSel = document.getElementById("auto-person-select");
    const prSel = document.getElementById("auto-property-select");
    if (!pSel || !prSel) return;

    pSel.innerHTML = "";
    const persons = detail.persons || [];
    if (persons.length === 0) {
      const o = document.createElement("option");
      o.value = "0";
      o.textContent = "Nenhuma pessoa nesta sessão";
      pSel.appendChild(o);
    } else {
      persons.forEach((p) => {
        const o = document.createElement("option");
        o.value = String(p.id);
        o.textContent = p.display_name;
        pSel.appendChild(o);
      });
    }

    prSel.innerHTML = "";
    const noneOpt = document.createElement("option");
    noneOpt.value = "0";
    noneOpt.textContent = "Nenhum imóvel selecionado";
    prSel.appendChild(noneOpt);
    (detail.properties || []).forEach((pr) => {
      const o = document.createElement("option");
      o.value = String(pr.id);
      o.textContent = pr.label;
      prSel.appendChild(o);
    });
    if ((detail.properties || []).length > 0) {
      prSel.selectedIndex = 1;
    }

    refreshAutoPayload();
  });
}

function refreshAutoPayload() {
  if (!backend) return;
  const sid = parseInt(document.getElementById("auto-session-select")?.value || "0", 10);
  const pid = parseInt(document.getElementById("auto-person-select")?.value || "0", 10);
  const prid = parseInt(document.getElementById("auto-property-select")?.value || "0", 10);
  if (!sid) return;

  backend.get_automation_payload(sid, pid, prid, (jsonStr) => {
    const data = JSON.parse(jsonStr || "{}");
    autoState.payloadValues = data.values || {};
    autoState.availableKeys = data.labels || {};
    const count = Object.keys(autoState.payloadValues).length;
    const pill = document.getElementById("auto-payload-count");
    if (pill) {
      pill.textContent = count === 1 ? "1 campo pronto" : `${count} campos prontos`;
    }
    // Atualiza valores na tabela caso já exista um scan aberto
    if (autoState.scannedFields.length > 0) {
      autoState.scannedFields.forEach((f) => {
        if (f.field_key && autoState.payloadValues[f.field_key] !== undefined) {
          f.value = autoState.payloadValues[f.field_key];
          f.enabled = Boolean(f.value);
        }
      });
      renderAutoMappingTable();
    }
  });
}

function loadAutomationProfiles() {
  if (!backend || !backend.list_site_profiles) return;
  backend.list_site_profiles((jsonStr) => {
    autoState.profiles = JSON.parse(jsonStr || "[]");
    renderAutomationProfiles();
  });
}

function renderAutomationProfiles() {
  const grids = {
    freeImovel: document.getElementById("auto-free-imovel-grid"),
    freePessoa: document.getElementById("auto-free-pessoa-grid"),
    paidImovel: document.getElementById("auto-paid-imovel-grid"),
    paidPessoa: document.getElementById("auto-paid-pessoa-grid"),
  };
  if (!grids.freeImovel) return;

  Object.values(grids).forEach((g) => { if (g) g.innerHTML = ""; });

  let freeCount = 0;
  let paidCount = 0;
  const activeQueueId = autoState.queueIndex >= 0 ? autoState.selectedProfileIds[autoState.queueIndex] : null;

  autoState.profiles.forEach((prof) => {
    const isPaid = prof.billing === "pago";
    const isImovel = prof.scope === "imovel";
    if (isPaid) paidCount++;
    else freeCount++;

    const targetGrid = isPaid
      ? (isImovel ? grids.paidImovel : grids.paidPessoa)
      : (isImovel ? grids.freeImovel : grids.freePessoa);
    if (!targetGrid) return;

    const isSelected = autoState.selectedProfileIds.includes(prof.id);
    const isCurrentInQueue = activeQueueId === prof.id;
    const isChrome = prof.engine === "chrome";
    const engineLabel = isChrome ? "Chrome Dedicado" : "Navegador Embutido";
    const mapCount = (prof.mappings || []).length;
    const mapInfo = mapCount > 0 ? ` — ${mapCount} campos` : "";

    const card = document.createElement("div");
    card.className = "auto-profile-card" + (isSelected ? " selected" : "") + (isCurrentInQueue ? " active-queue" : "");

    card.innerHTML = `
      <div class="auto-profile-top">
        <label class="auto-select-btn" title="Incluir este portal na fila de requisição de certidões">
          <input type="checkbox" ${isSelected ? "checked" : ""} onchange="toggleProfileSelection('${esc(prof.id)}')" />
          <span class="auto-profile-title">${esc(prof.name)}</span>
        </label>
      </div>
      <div class="auto-profile-notes">${esc(prof.notes || prof.url || "Sem observações")}</div>
      <div class="auto-profile-footer">
        <span class="engine-badge ${isChrome ? "chrome" : "embedded"}">${engineLabel}${esc(mapInfo)}</span>
        <div style="display:flex;gap:6px;">
          <button class="btn btn-primary" style="height:26px;padding:0 10px;font-size:11.5px;" onclick="openAutomationProfile('${esc(prof.id)}')">Abrir</button>
          <button class="btn" style="height:26px;padding:0 8px;font-size:11px;" title="Excluir perfil" onclick="deleteAutomationProfile('${esc(prof.id)}')">Excluir</button>
        </div>
      </div>
    `;
    targetGrid.appendChild(card);
  });

  const freePill = document.getElementById("auto-free-count");
  const paidPill = document.getElementById("auto-paid-count");
  if (freePill) freePill.textContent = freeCount === 1 ? "1 portal" : `${freeCount} portais`;
  if (paidPill) paidPill.textContent = paidCount === 1 ? "1 portal" : `${paidCount} portais`;

  renderSelectedSitesQueue();
}

function toggleProfileSelection(profileId) {
  const idx = autoState.selectedProfileIds.indexOf(profileId);
  if (idx >= 0) {
    autoState.selectedProfileIds.splice(idx, 1);
    autoState.completedProfileIds.delete(profileId);
    if (autoState.queueIndex >= autoState.selectedProfileIds.length) {
      autoState.queueIndex = autoState.selectedProfileIds.length - 1;
    }
  } else {
    autoState.selectedProfileIds.push(profileId);
  }
  renderAutomationProfiles();
}

function selectProfilesByFilter(billing, scope) {
  autoState.profiles.forEach((p) => {
    if (p.billing !== billing) return;
    if (scope !== "all" && p.scope !== scope) return;
    if (!autoState.selectedProfileIds.includes(p.id)) {
      autoState.selectedProfileIds.push(p.id);
    }
  });
  renderAutomationProfiles();
}

function deselectProfilesByBilling(billing) {
  const removeSet = new Set(autoState.profiles.filter((p) => p.billing === billing).map((p) => p.id));
  autoState.selectedProfileIds = autoState.selectedProfileIds.filter((id) => !removeSet.has(id));
  removeSet.forEach((id) => autoState.completedProfileIds.delete(id));
  if (autoState.queueIndex >= autoState.selectedProfileIds.length) {
    autoState.queueIndex = autoState.selectedProfileIds.length - 1;
  }
  renderAutomationProfiles();
}

function clearSelectedSites() {
  autoState.selectedProfileIds = [];
  autoState.completedProfileIds.clear();
  autoState.queueIndex = -1;
  renderAutomationProfiles();
}

function renderSelectedSitesQueue() {
  const pill = document.getElementById("auto-selected-pill");
  const chips = document.getElementById("auto-queue-chips");
  const btnStart = document.getElementById("btn-queue-start");
  const btnPrev = document.getElementById("btn-queue-prev");
  const btnNext = document.getElementById("btn-queue-next");
  const btnClear = document.getElementById("btn-queue-clear");

  const total = autoState.selectedProfileIds.length;
  if (pill) {
    if (total === 0) pill.textContent = "Nenhum portal selecionado";
    else if (autoState.queueIndex >= 0) pill.textContent = `Portal ${autoState.queueIndex + 1} de ${total}`;
    else pill.textContent = total === 1 ? "1 portal selecionado" : `${total} portais selecionados`;
  }

  if (btnStart) btnStart.disabled = total === 0;
  if (btnClear) btnClear.disabled = total === 0;
  if (btnPrev) btnPrev.disabled = total === 0 || autoState.queueIndex <= 0;
  if (btnNext) btnNext.disabled = total === 0 || autoState.queueIndex < 0;

  if (!chips) return;
  if (total === 0) {
    chips.innerHTML = '<span class="page-subtitle" style="margin:0;">Marque os portais desejados acima para montar sua sessão de solicitação de certidões.</span>';
    return;
  }

  chips.innerHTML = "";
  autoState.selectedProfileIds.forEach((pid, idx) => {
    const tjrjItem = autoState.tjrjQueueItems[pid];
    const prof = tjrjItem
      ? { id: pid, name: tjrjItem.name }
      : autoState.profiles.find((p) => p.id === pid);
    if (!prof) return;
    const isCur = idx === autoState.queueIndex;
    const isDone = autoState.completedProfileIds.has(pid);
    const chip = document.createElement("button");
    chip.className = "auto-queue-chip" + (isCur ? " current" : "") + (isDone ? " done" : "");
    chip.title = `Abrir ${prof.name}`;
    chip.textContent = `${idx + 1}. ${prof.name}`;
    chip.onclick = () => openQueuedSiteAt(idx);
    chips.appendChild(chip);
  });
}

function openQueuedSiteAt(idx) {
  if (idx < 0 || idx >= autoState.selectedProfileIds.length) return;
  autoState.queueIndex = idx;
  const pid = autoState.selectedProfileIds[idx];
  const tjrjItem = autoState.tjrjQueueItems[pid];
  if (tjrjItem) {
    if (backend && backend.set_tjrj_selection) {
      backend.set_tjrj_selection(JSON.stringify({
        comarca: tjrjItem.comarca,
        cert_label: tjrjItem.certLabel,
      }));
    }
    openAutomationProfile(tjrjItem.profileId);
  } else {
    if (backend && backend.set_tjrj_selection) {
      backend.set_tjrj_selection("{}");
    }
    openAutomationProfile(pid);
  }
  renderAutomationProfiles();
}

function onTjrjComarcaChange() {
  const sel = document.getElementById("tjrj-comarca-select");
  const wrap = document.getElementById("tjrj-comarca-custom-wrap");
  if (!sel || !wrap) return;
  wrap.classList.toggle("hidden", sel.value !== "__outra__");
}

function addTjrjSubCertsToQueue() {
  const sel = document.getElementById("tjrj-comarca-select");
  let comarca = sel ? sel.value : "Capital";
  if (comarca === "__outra__") {
    comarca = (document.getElementById("tjrj-comarca-custom")?.value || "").trim();
    if (!comarca) {
      showToast("Digite o nome da comarca desejada", "error");
      return;
    }
  }

  const checks = Array.from(document.querySelectorAll(".tjrj-cert-chk:checked"));
  if (checks.length === 0) {
    showToast("Marque ao menos uma certidão do Portal Extrajudicial (TJRJ)", "error");
    return;
  }

  let added = 0;
  checks.forEach((chk) => {
    const certLabel = chk.value;
    const itemId = `tjrj__${comarca.toLowerCase().replace(/[^a-z0-9]+/g, "_")}__${certLabel.toLowerCase().replace(/[^a-z0-9]+/g, "_")}`;
    if (!autoState.selectedProfileIds.includes(itemId)) {
      autoState.tjrjQueueItems[itemId] = {
        profileId: "portal_extrajudicial_tjrj",
        name: `TJRJ — ${certLabel} (${comarca})`,
        comarca,
        certLabel,
      };
      autoState.selectedProfileIds.push(itemId);
      added++;
    }
  });

  renderAutomationProfiles();
  if (added > 0) {
    showToast(
      added === 1
        ? "1 certidão do TJRJ adicionada à fila"
        : `${added} certidões do TJRJ adicionadas à fila`,
      "success"
    );
  } else {
    showToast("As certidões selecionadas já estão na fila", "info");
  }
}

function startSelectedSitesQueue() {
  if (autoState.selectedProfileIds.length === 0) return;
  autoState.completedProfileIds.clear();
  openQueuedSiteAt(0);
}

function stepSelectedSitesQueue(delta) {
  const next = autoState.queueIndex + delta;
  if (next >= 0 && next < autoState.selectedProfileIds.length) {
    openQueuedSiteAt(next);
  }
}

function completeAndNextSite() {
  if (autoState.queueIndex < 0 || autoState.queueIndex >= autoState.selectedProfileIds.length) return;
  const curId = autoState.selectedProfileIds[autoState.queueIndex];
  autoState.completedProfileIds.add(curId);
  if (autoState.queueIndex + 1 < autoState.selectedProfileIds.length) {
    openQueuedSiteAt(autoState.queueIndex + 1);
  } else {
    renderAutomationProfiles();
    showToast("Todos os portais selecionados na fila foram concluídos", "success");
  }
}

function openAutomationProfile(profileId) {
  const prof = autoState.profiles.find((p) => p.id === profileId);
  if (!prof || !backend) return;
  const urlInp = document.getElementById("auto-url-input");
  const engSel = document.getElementById("auto-engine-select");
  if (urlInp) urlInp.value = prof.url === "about:blank" ? "" : (prof.url || "");
  if (engSel) engSel.value = prof.engine || "embedded";
  autoState.activeEngine = prof.engine || "embedded";
  backend.open_automation_target(prof.url || "", prof.engine || "embedded", () => {});
}

function openCustomAutomationUrl() {
  if (!backend) return;
  const url = (document.getElementById("auto-url-input")?.value || "").trim();
  const engine = document.getElementById("auto-engine-select")?.value || "embedded";
  autoState.activeEngine = engine;
  backend.open_automation_target(url, engine, () => {});
}

function deleteAutomationProfile(profileId) {
  if (!backend) return;
  backend.delete_site_profile(profileId, (ok) => {
    if (ok) {
      showToast("Perfil removido", "info");
      loadAutomationProfiles();
    }
  });
}

let _scrollToInspectorAfterScan = false;

function scanCurrentAutomationPage(scrollToTable = false) {
  if (!backend) return;
  const sid = parseInt(document.getElementById("auto-session-select")?.value || "0", 10);
  const pid = parseInt(document.getElementById("auto-person-select")?.value || "0", 10);
  const prid = parseInt(document.getElementById("auto-property-select")?.value || "0", 10);
  const useOllama = Boolean(document.getElementById("auto-use-ollama")?.checked);

  if (!sid) {
    showToast("Selecione uma sessão antes de analisar a página", "error");
    return;
  }

  _scrollToInspectorAfterScan = Boolean(scrollToTable);
  const metaEl = document.getElementById("auto-scan-meta");
  if (metaEl) metaEl.textContent = "Analisando campos visíveis na página atual";

  if (backend.scan_current_page_async) {
    backend.scan_current_page_async(sid, pid, prid, useOllama);
  } else {
    backend.scan_current_page(sid, pid, prid, useOllama, (jsonStr) => {
      onAutomationScanReady(JSON.parse(jsonStr || "{}"));
    });
  }
}

function onAutomationScanReady(res) {
  const metaEl = document.getElementById("auto-scan-meta");
  if (!res.ok) {
    showToast(res.error || "Não foi possível analisar a página", "error");
    if (metaEl) metaEl.textContent = res.error || "Falha na análise.";
    return;
  }

  autoState.currentUrl = res.url || "";
  autoState.currentTitle = res.title || "";
  autoState.activeEngine = res.engine || autoState.activeEngine;
  autoState.scannedFields = res.fields || [];
  autoState.availableKeys = res.available_keys || autoState.availableKeys;
  autoState.payloadValues = res.payload_values || autoState.payloadValues;

  const total = autoState.scannedFields.length;
  const mapped = autoState.scannedFields.filter((f) => f.field_key).length;
  if (metaEl) {
    const profNote = res.matched_profile ? ` — Perfil reconhecido: ${res.matched_profile.name}` : "";
    metaEl.textContent = `${total} campos visíveis encontrados (${mapped} mapeados automaticamente)${profNote}`;
  }

  renderAutoMappingTable();
  const hasPreset = Boolean(res.matched_profile && (res.matched_profile.preset_steps?.length || res.matched_profile.id === "portal_extrajudicial_tjrj"));
  const btnFill = document.getElementById("btn-fill-now");
  const btnFillTop = document.getElementById("btn-fill-top");
  const btnSave = document.getElementById("btn-save-profile");
  if (btnFill) btnFill.disabled = total === 0 && !hasPreset;
  if (btnFillTop) btnFillTop.disabled = total === 0 && !hasPreset;
  if (btnSave) btnSave.disabled = total === 0;

  if (_scrollToInspectorAfterScan) {
    _scrollToInspectorAfterScan = false;
    metaEl?.scrollIntoView({ behavior: "smooth", block: "center" });
  }
}

function renderAutoMappingTable() {
  const wrap = document.getElementById("auto-mapping-wrap");
  const tbody = document.getElementById("auto-mapping-tbody");
  if (!wrap || !tbody) return;

  if (autoState.scannedFields.length === 0) {
    wrap.classList.add("hidden");
    tbody.innerHTML = "";
    return;
  }

  wrap.classList.remove("hidden");
  tbody.innerHTML = "";

  const keyEntries = Object.entries(autoState.availableKeys || {});

  autoState.scannedFields.forEach((f, idx) => {
    const tr = document.createElement("tr");

    // 1. Checkbox
    const tdChk = document.createElement("td");
    const chk = document.createElement("input");
    chk.type = "checkbox";
    chk.checked = Boolean(f.enabled);
    chk.onchange = () => {
      autoState.scannedFields[idx].enabled = chk.checked;
    };
    tdChk.appendChild(chk);

    // 2. Campo na Página
    const tdField = document.createElement("td");
    const srcMap = { perfil: "Perfil", heuristica: "Regra Local", ollama: "Ollama Local", requerente: "Seus Dados" };
    const srcTag = srcMap[f.source] ? `<span class="auto-src-tag">${srcMap[f.source]}</span>` : "";
    tdField.innerHTML = `
      <div class="auto-field-name">${esc(f.label || f.selector)}</div>
      <div class="auto-field-meta"><span>${esc(f.type || f.tag)}</span>${srcTag}</div>
    `;

    // 3. Seletor da Chave da Sessão
    const tdKey = document.createElement("td");
    const sel = document.createElement("select");
    sel.className = "select";
    sel.style.height = "28px";
    sel.style.fontSize = "11.5px";
    const emptyOpt = document.createElement("option");
    emptyOpt.value = "";
    emptyOpt.textContent = "Não mapear";
    sel.appendChild(emptyOpt);

    keyEntries.forEach(([k, lbl]) => {
      const o = document.createElement("option");
      o.value = k;
      o.textContent = lbl;
      if (f.field_key === k) o.selected = true;
      sel.appendChild(o);
    });

    sel.onchange = () => {
      const chosen = sel.value;
      autoState.scannedFields[idx].field_key = chosen;
      const newVal = chosen ? (autoState.payloadValues[chosen] || "") : "";
      autoState.scannedFields[idx].value = newVal;
      autoState.scannedFields[idx].enabled = Boolean(chosen && newVal);
      renderAutoMappingTable();
    };
    tdKey.appendChild(sel);

    // 4. Valor editável
    const tdVal = document.createElement("td");
    const inp = document.createElement("input");
    inp.type = "text";
    inp.className = "input";
    inp.style.height = "28px";
    inp.style.fontSize = "11.5px";
    inp.value = f.value || "";
    inp.placeholder = "Sem valor";
    inp.oninput = () => {
      autoState.scannedFields[idx].value = inp.value;
      autoState.scannedFields[idx].enabled = Boolean(inp.value.trim());
      chk.checked = autoState.scannedFields[idx].enabled;
    };
    tdVal.appendChild(inp);

    tr.appendChild(tdChk);
    tr.appendChild(tdField);
    tr.appendChild(tdKey);
    tr.appendChild(tdVal);
    tbody.appendChild(tr);
  });
}

function executeAutomationFillNow() {
  if (!backend) return;
  const payload = JSON.stringify(autoState.scannedFields);
  if (backend.execute_automation_fill_async) {
    backend.execute_automation_fill_async(payload, false);
  } else {
    backend.execute_automation_fill(payload, false, (jsonStr) => {
      onAutomationFillReady(JSON.parse(jsonStr || "{}"));
    });
  }
}

function onAutomationFillReady(res) {
  if (!res.ok) {
    showToast(res.error || "Erro ao preencher campos", "error");
  }
}

function resumeAutomationFill() {
  if (!backend) return;
  backend.resume_automation_fill((jsonStr) => {
    const res = JSON.parse(jsonStr || "{}");
    if (!res.ok) {
      showToast(res.error || "Não foi possível retomar", "error");
    }
  });
}

function cancelAutomationPause() {
  if (!backend) return;
  backend.cancel_automation_pause();
}

function promptSaveCurrentProfile() {
  const defaultName = autoState.currentTitle || "Novo Perfil de Site";
  const body = `
    <div class="field-group" style="margin-bottom:10px;">
      <label for="prof-name-input">Nome do Perfil</label>
      <input id="prof-name-input" class="input" type="text" value="${esc(defaultName)}" />
    </div>
    <div class="field-group" style="margin-bottom:10px;">
      <label for="prof-url-input">Endereço do Site</label>
      <input id="prof-url-input" class="input" type="text" value="${esc(autoState.currentUrl)}" />
    </div>
    <div class="field-group">
      <label for="prof-engine-input">Motor do Navegador</label>
      <select id="prof-engine-input" class="select">
        <option value="embedded" ${autoState.activeEngine === "embedded" ? "selected" : ""}>Navegador Embutido (Portais Abertos)</option>
        <option value="chrome" ${autoState.activeEngine === "chrome" ? "selected" : ""}>Chrome Dedicado (Certificado Digital / Autenticação)</option>
      </select>
    </div>
    <div class="form-grid" style="margin-top:10px;">
      <div class="field-group">
        <label for="prof-billing-input">Tipo de Certidão</label>
        <select id="prof-billing-input" class="select">
          <option value="gratuito" ${autoState.activeEngine === "embedded" ? "selected" : ""}>Certidão Gratuita</option>
          <option value="pago" ${autoState.activeEngine === "chrome" ? "selected" : ""}>Certidão Paga</option>
        </select>
      </div>
      <div class="field-group">
        <label for="prof-scope-input">Categoria</label>
        <select id="prof-scope-input" class="select">
          <option value="pessoa">De Pessoas Físicas</option>
          <option value="imovel">De Imóveis</option>
        </select>
      </div>
    </div>
  `;
  openModal("Salvar Perfil de Site", body, [
    { label: "Cancelar", cls: "btn", onClick: closeModal },
    {
      label: "Salvar Perfil",
      cls: "btn btn-primary",
      onClick: () => {
        const name = (document.getElementById("prof-name-input")?.value || "").trim();
        const url = (document.getElementById("prof-url-input")?.value || "").trim();
        const engine = document.getElementById("prof-engine-input")?.value || "embedded";
        const billing = document.getElementById("prof-billing-input")?.value || "gratuito";
        const scope = document.getElementById("prof-scope-input")?.value || "pessoa";
        if (!name) return;
        const mappings = autoState.scannedFields
          .filter((f) => f.field_key)
          .map((f) => ({
            selector: f.selector,
            label: f.label,
            field_key: f.field_key,
            type: f.type || "text",
          }));
        const profObj = {
          name,
          url,
          engine,
          billing,
          scope,
          category: engine === "chrome" ? "cartorio" : "prefeitura",
          requires_auth: engine === "chrome",
          notes: `Mapeamento salvo automaticamente (${mappings.length} campos).`,
          mappings,
        };
        backend.save_site_profile(JSON.stringify(profObj), () => {
          closeModal();
          loadAutomationProfiles();
        });
      },
    },
  ]);
}

function onAutomationStatusChanged(st) {
  const badge = document.getElementById("auto-engine-badge");
  const pauseBanner = document.getElementById("auto-pause-banner");
  const pauseReason = document.getElementById("auto-pause-reason");

  if (badge) {
    const engName = st.engine === "chrome" ? "Chrome Dedicado" : "Navegador Embutido";
    if (st.state === "paused") {
      badge.textContent = `${engName} — Aguardando Ação Manual`;
    } else if (st.state === "done") {
      badge.textContent = `${engName} — Preenchimento Concluído`;
    } else {
      badge.textContent = `${engName} — Ativo`;
    }
  }

  if (pauseBanner) {
    const isPaused = st.state === "paused";
    pauseBanner.classList.toggle("hidden", !isPaused);
    if (isPaused && pauseReason) {
      pauseReason.textContent = st.paused_reason || "Resolva a verificação no navegador e clique em Retomar Preenchimento.";
    }
  }
}

function appendAutoLog(entry) {
  autoState.logs.unshift(entry);
  if (autoState.logs.length > 40) autoState.logs.pop();
  const list = document.getElementById("auto-logs-list");
  if (!list) return;
  list.innerHTML = "";
  autoState.logs.forEach((it) => {
    const row = document.createElement("div");
    row.className = `auto-log-item ${it.level || "info"}`;
    row.innerHTML = `<span class="auto-log-time">${esc(it.time || "")}</span><span class="auto-log-msg">${esc(it.message || "")}</span>`;
    list.appendChild(row);
  });
}

function clearAutoLogs() {
  autoState.logs = [];
  const list = document.getElementById("auto-logs-list");
  if (list) list.innerHTML = '<div class="auto-log-empty">Nenhuma ação executada nesta sessão.</div>';
}

// ── Explorador de Arquivos Integrado + Prévia Rápida (aba Upload) ──
const expState = {
  initialized: false,
  currentPath: "",
  parentPath: "",
  isPinned: false,
  shortcuts: [],
  drives: [],
  pinned: [],
  folders: [],
  files: [],
  selectedPaths: new Set(),
  previewPath: "",
  filterTimer: null,
};

function initExplorerIfNeeded() {
  if (!backend || !backend.get_explorer_shortcuts) return;
  if (expState.initialized) {
    loadExplorerShortcuts(false);
    return;
  }
  expState.initialized = true;
  loadExplorerShortcuts(true);
}

function loadExplorerShortcuts(navigateInitial = false) {
  if (!backend || !backend.get_explorer_shortcuts) return;
  backend.get_explorer_shortcuts((jsonStr) => {
    const data = JSON.parse(jsonStr || "{}");
    expState.shortcuts = data.shortcuts || [];
    expState.drives = data.drives || [];
    expState.pinned = data.pinned || [];
    renderExplorerShortcuts();
    if (navigateInitial && data.initial_dir) {
      navigateExplorer(data.initial_dir);
    }
  });
}

function renderExplorerShortcuts() {
  const box = document.getElementById("explorer-shortcuts");
  if (!box) return;
  box.innerHTML = "";

  const allChips = [
    ...expState.pinned,
    ...expState.shortcuts,
    ...expState.drives,
  ];
  const seen = new Set();

  allChips.forEach((item) => {
    const key = (item.path || "").toLowerCase();
    if (!key || seen.has(key)) return;
    seen.add(key);

    const btn = document.createElement("button");
    const isActive = expState.currentPath.toLowerCase() === key;
    btn.className = "exp-chip" + (isActive ? " active" : "") + (item.kind === "pinned" ? " pinned" : "");
    btn.title = item.path;
    btn.textContent = item.kind === "pinned" ? `Favorito: ${item.label}` : item.label;
    btn.onclick = () => navigateExplorer(item.path);
    box.appendChild(btn);
  });
}

function navigateExplorer(dirPath) {
  if (!backend || !backend.list_directory || !dirPath) return;
  const query = (document.getElementById("explorer-search")?.value || "").trim();
  const sortBy = document.getElementById("explorer-sort")?.value || "recent";

  backend.list_directory(dirPath, query, sortBy, (jsonStr) => {
    const res = JSON.parse(jsonStr || "{}");
    if (!res.ok) {
      showToast(res.error || "Não foi possível abrir a pasta", "error");
      return;
    }

    const changedDir = expState.currentPath !== res.current_path;
    expState.currentPath = res.current_path || "";
    expState.parentPath = res.parent_path || "";
    expState.isPinned = Boolean(res.is_pinned);
    expState.folders = res.folders || [];
    expState.files = res.files || [];
    if (changedDir) {
      expState.selectedPaths.clear();
    }

    const upBtn = document.getElementById("btn-exp-up");
    if (upBtn) upBtn.disabled = !expState.parentPath;

    const pinBtn = document.getElementById("btn-pin-folder");
    if (pinBtn) {
      pinBtn.textContent = expState.isPinned ? "Desafixar Pasta" : "Fixar Pasta";
    }

    renderExplorerShortcuts();
    renderExplorerBreadcrumbs(res.breadcrumbs || []);
    renderExplorerList();
    updateExplorerSelectionBar();
  });
}

function refreshExplorer() {
  if (expState.currentPath) {
    navigateExplorer(expState.currentPath);
  } else {
    loadExplorerShortcuts(true);
  }
}

function explorerGoUp() {
  if (expState.parentPath) {
    const searchEl = document.getElementById("explorer-search");
    if (searchEl) searchEl.value = "";
    navigateExplorer(expState.parentPath);
  }
}

function onExplorerFilterInput() {
  if (expState.filterTimer) clearTimeout(expState.filterTimer);
  expState.filterTimer = setTimeout(() => {
    refreshExplorer();
  }, 180);
}

function togglePinCurrentFolder() {
  if (!backend || !expState.currentPath) return;
  backend.toggle_pin_folder(expState.currentPath, (pinned) => {
    expState.isPinned = Boolean(pinned);
    const pinBtn = document.getElementById("btn-pin-folder");
    if (pinBtn) pinBtn.textContent = expState.isPinned ? "Desafixar Pasta" : "Fixar Pasta";
    loadExplorerShortcuts(false);
  });
}

function openCurrentFolderInWindows() {
  if (!backend || !expState.currentPath) return;
  backend.open_in_windows_explorer(expState.currentPath);
}

function renderExplorerBreadcrumbs(crumbs) {
  const box = document.getElementById("explorer-breadcrumbs");
  if (!box) return;
  box.innerHTML = "";
  crumbs.forEach((c, idx) => {
    if (idx > 0) {
      const sep = document.createElement("span");
      sep.className = "exp-crumb-sep";
      sep.textContent = "/";
      box.appendChild(sep);
    }
    const btn = document.createElement("button");
    btn.className = "exp-crumb" + (idx === crumbs.length - 1 ? " current" : "");
    btn.textContent = c.label;
    btn.onclick = () => {
      const searchEl = document.getElementById("explorer-search");
      if (searchEl) searchEl.value = "";
      navigateExplorer(c.path);
    };
    box.appendChild(btn);
  });
  box.scrollLeft = box.scrollWidth;
}

function renderExplorerList() {
  const list = document.getElementById("explorer-list");
  if (!list) return;
  list.innerHTML = "";

  if (expState.folders.length === 0 && expState.files.length === 0) {
    list.innerHTML = '<div class="empty-state">Nenhuma pasta ou documento suportado neste diretório</div>';
    return;
  }

  // 1. Pastas primeiro
  expState.folders.forEach((folder) => {
    const row = document.createElement("div");
    row.className = "exp-row";
    row.innerHTML = `
      <svg class="exp-icon folder" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
        <path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/>
      </svg>
      <span class="exp-name">${esc(folder.name)}</span>
      <span class="exp-meta">${esc(folder.modified)}</span>
    `;
    row.ondblclick = () => {
      const searchEl = document.getElementById("explorer-search");
      if (searchEl) searchEl.value = "";
      navigateExplorer(folder.path);
    };
    row.onclick = () => {
      const searchEl = document.getElementById("explorer-search");
      if (searchEl) searchEl.value = "";
      navigateExplorer(folder.path);
    };
    list.appendChild(row);
  });

  // 2. Arquivos suportados (PDF / Imagens)
  expState.files.forEach((file) => {
    const row = document.createElement("div");
    const isSel = expState.selectedPaths.has(file.path);
    const isPrev = expState.previewPath === file.path;
    row.className = "exp-row" + (isSel ? " selected" : "") + (isPrev ? " previewing" : "");
    row.draggable = true;

    const chk = document.createElement("input");
    chk.type = "checkbox";
    chk.checked = isSel;
    chk.onclick = (e) => {
      e.stopPropagation();
      toggleExplorerFileSelection(file.path);
    };

    const iconSvg = file.is_pdf
      ? `<svg class="exp-icon pdf" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/></svg>`
      : `<svg class="exp-icon img" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="8.5" cy="8.5" r="1.5"/><polyline points="21 15 16 10 5 21"/></svg>`;

    const infoFrag = document.createElement("div");
    infoFrag.style.display = "contents";
    infoFrag.innerHTML = `
      ${iconSvg}
      <span class="exp-name" title="${esc(file.name)}">${esc(file.name)}</span>
      <span class="exp-meta">${esc(file.ext)} — ${esc(file.size_label)}</span>
    `;

    const pushBtn = document.createElement("button");
    pushBtn.className = "exp-push-btn";
    pushBtn.textContent = "Enviar";
    pushBtn.title = "Enviar imediatamente para a fila de extração";
    pushBtn.onclick = (e) => {
      e.stopPropagation();
      pushFilesToQueue([file.path]);
    };

    row.appendChild(chk);
    row.appendChild(infoFrag);
    row.appendChild(pushBtn);

    // 1 clique -> Prévia Rápida (ou Ctrl+Click para selecionar vários)
    row.onclick = (e) => {
      if (e.ctrlKey || e.metaKey) {
        toggleExplorerFileSelection(file.path);
      } else {
        openQuickPreview(file.path);
      }
    };

    // Duplo clique -> Click & Push imediato para a fila
    row.ondblclick = (e) => {
      e.stopPropagation();
      pushFilesToQueue([file.path]);
    };

    // Arrastar do explorador interno para a zona de Upload
    row.ondragstart = (e) => {
      const paths = expState.selectedPaths.has(file.path)
        ? Array.from(expState.selectedPaths)
        : [file.path];
      e.dataTransfer.setData("application/x-docfiller-paths", JSON.stringify(paths));
      e.dataTransfer.effectAllowed = "copy";
    };

    list.appendChild(row);
  });
}

function toggleExplorerFileSelection(filePath) {
  if (expState.selectedPaths.has(filePath)) {
    expState.selectedPaths.delete(filePath);
  } else {
    expState.selectedPaths.add(filePath);
  }
  renderExplorerList();
  updateExplorerSelectionBar();
}

function clearExplorerSelection() {
  expState.selectedPaths.clear();
  renderExplorerList();
  updateExplorerSelectionBar();
}

function updateExplorerSelectionBar() {
  const count = expState.selectedPaths.size;
  const lbl = document.getElementById("explorer-sel-count");
  const btnSend = document.getElementById("btn-exp-send");
  const btnClear = document.getElementById("btn-exp-clear");

  if (lbl) {
    if (count === 0) lbl.textContent = "Nenhum arquivo selecionado";
    else if (count === 1) lbl.textContent = "1 arquivo selecionado";
    else lbl.textContent = `${count} arquivos selecionados`;
  }
  if (btnSend) btnSend.disabled = count === 0;
  if (btnClear) btnClear.disabled = count === 0;
}

function pushFilesToQueue(paths) {
  if (!backend || !backend.enqueue_explorer_files || !paths || paths.length === 0) return;
  const sid = typeof getUploadSessionId === "function" ? getUploadSessionId() : 0;
  const readingMode = typeof getUploadReadingMode === "function" ? getUploadReadingMode() : "auto";
  backend.enqueue_explorer_files(JSON.stringify(paths), sid, readingMode, (ok) => {
    if (ok) {
      const modeMap = { auto: " (Automático)", vision: " (Forçar Visão)", ocr: " (Forçar OCR)" };
      const modeTxt = modeMap[readingMode] || "";
      const msg = paths.length === 1
        ? `Arquivo enviado para a fila de extração${modeTxt}`
        : `${paths.length} arquivos enviados para a fila de extração${modeTxt}`;
      showToast(msg, "info");
    }
  });
}

function sendSelectedExplorerFiles() {
  const paths = Array.from(expState.selectedPaths);
  if (paths.length === 0) return;
  pushFilesToQueue(paths);
  clearExplorerSelection();
}

// ── Prévia Rápida (1ª página via PyMuPDF) ──
function openQuickPreview(filePath) {
  if (!backend || !backend.get_quick_preview) return;
  expState.previewPath = filePath;
  renderExplorerList();

  const card = document.getElementById("quick-preview-card");
  const titleEl = document.getElementById("qp-filename");
  const metaEl = document.getElementById("qp-meta");
  const canvas = document.getElementById("qp-canvas");
  if (!card || !canvas) return;

  card.classList.remove("hidden");
  if (titleEl) titleEl.textContent = filePath.split(/[\\/]/).pop() || filePath;
  if (metaEl) metaEl.textContent = "Gerando prévia rápida";
  canvas.innerHTML = '<div class="empty-state">Carregando prévia do documento</div>';

  backend.get_quick_preview(filePath, (jsonStr) => {
    if (expState.previewPath !== filePath) return;
    const res = JSON.parse(jsonStr || "{}");
    if (!res.ok) {
      if (metaEl) metaEl.textContent = res.error || "Falha na prévia";
      canvas.innerHTML = `<div class="empty-state">${esc(res.error || "Não foi possível gerar prévia")}</div>`;
      return;
    }
    if (titleEl) titleEl.textContent = res.filename || "";
    const pgTxt = res.pages === 1 ? "1 página" : `${res.pages} páginas`;
    if (metaEl) metaEl.textContent = `${res.ext} — ${pgTxt} — ${res.size_label} — Modificado em ${res.modified}`;
    canvas.innerHTML = `<img src="${res.data_url}" alt="Prévia rápida do documento" />`;
  });
}

function closeQuickPreview() {
  expState.previewPath = "";
  const card = document.getElementById("quick-preview-card");
  if (card) card.classList.add("hidden");
  renderExplorerList();
}

function sendQuickPreviewFile() {
  if (!expState.previewPath) return;
  pushFilesToQueue([expState.previewPath]);
}

// ── Drag-and-Drop interno do Explorador para a Dropzone ──
function onExplorerDragOver(e) {
  if (e.dataTransfer && Array.from(e.dataTransfer.types || []).includes("application/x-docfiller-paths")) {
    e.preventDefault();
    e.dataTransfer.dropEffect = "copy";
    document.getElementById("dropzone")?.classList.add("dragover");
  }
}

function onExplorerDragLeave(e) {
  document.getElementById("dropzone")?.classList.remove("dragover");
}

function onExplorerDrop(e) {
  document.getElementById("dropzone")?.classList.remove("dragover");
  const raw = e.dataTransfer?.getData("application/x-docfiller-paths");
  if (raw) {
    e.preventDefault();
    e.stopPropagation();
    try {
      const paths = JSON.parse(raw);
      if (Array.isArray(paths) && paths.length > 0) {
        pushFilesToQueue(paths);
        clearExplorerSelection();
      }
    } catch (_err) {}
  }
}

// ── Desfazer (Undo) exclusivo da aba Sessões ──
function updateSessionUndoButton(canUndo, label) {
  const btn = document.getElementById("btn-session-undo");
  if (!btn) return;
  btn.disabled = !canUndo;
  btn.style.opacity = canUndo ? "1" : "0.4";
  btn.title = canUndo && label
    ? `Desfazer: ${label} (Ctrl+Z)`
    : "Nenhuma alteração para desfazer na aba Sessões (Ctrl+Z)";
}

function undoSessionChange() {
  if (!backend || !backend.undo_session_action) return;
  backend.undo_session_action((restoredSid) => {
    if (restoredSid && restoredSid > 0) {
      state.editingFieldId = null;
      loadSessions(restoredSid);
    }
  });
}

// ── Menu de Contexto Customizado (Botão Direito em Pessoas e Imóveis) ──
function openContextMenu(x, y, items) {
  const menu = document.getElementById("context-menu");
  if (!menu) return;
  menu.innerHTML = "";
  items.forEach((it) => {
    if (it.sep) {
      const sep = document.createElement("div");
      sep.className = "ctx-sep";
      menu.appendChild(sep);
      return;
    }
    const btn = document.createElement("button");
    btn.className = "ctx-item" + (it.danger ? " danger" : "");
    btn.textContent = it.label;
    btn.onclick = (e) => {
      e.stopPropagation();
      closeContextMenu();
      if (typeof it.onClick === "function") it.onClick();
    };
    menu.appendChild(btn);
  });

  menu.classList.remove("hidden");
  const rect = menu.getBoundingClientRect();
  const maxX = window.innerWidth - rect.width - 8;
  const maxY = window.innerHeight - rect.height - 8;
  menu.style.left = Math.max(8, Math.min(x, maxX)) + "px";
  menu.style.top = Math.max(8, Math.min(y, maxY)) + "px";
}

function closeContextMenu() {
  const menu = document.getElementById("context-menu");
  if (menu) menu.classList.add("hidden");
}

function openEntityAreaContextMenu(e, entityType) {
  e.preventDefault();
  e.stopPropagation();
  if (entityType === "PERSON") {
    openContextMenu(e.clientX, e.clientY, [
      { label: "Nova Pessoa", onClick: () => promptAddPerson() },
    ]);
  } else if (entityType === "PROPERTY") {
    openContextMenu(e.clientX, e.clientY, [
      { label: "Novo Imóvel", onClick: () => promptAddProperty() },
    ]);
  }
}

function promptAddProperty() {
  if (!state.activeSessionId) return;
  const inp = document.createElement("input");
  inp.className = "input";
  inp.placeholder = "Endereço ou identificação do imóvel";
  openModal("Novo Imóvel", inp, [
    { label: "Cancelar", onClick: closeModal },
    {
      label: "Adicionar",
      primary: true,
      onClick: () => {
        if (!inp.value.trim()) return;
        closeModal();
        backend.create_property(state.activeSessionId, inp.value.trim(), (prid) => {
          state.activePropertyId = prid;
          selectSession(state.activeSessionId);
          showToast("Imóvel adicionado", "success");
        });
      },
    },
  ]);
  setTimeout(() => inp.focus(), 30);
}

// Fecha o menu customizado ao clicar fora, rolar ou apertar Esc, e bloqueia o menu padrão do Chromium fora de inputs
window.addEventListener("click", () => closeContextMenu());
window.addEventListener("keydown", (e) => {
  if (e.key === "Escape") closeContextMenu();
});
window.addEventListener("contextmenu", (e) => {
  const tag = (e.target && e.target.tagName || "").toUpperCase();
  if (tag !== "INPUT" && tag !== "TEXTAREA") {
    e.preventDefault();
  }
});
