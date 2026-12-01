"""
DocFiller v2.0 — Scripts DOM Universais (Embutido + Chrome Selenium)
====================================================================
JavaScript puro sem dependências externas, compatível com HTML clássico,
portais governamentais legados (tabelas/ASP.NET/JSF) e SPAs modernas
(React, Vue, Angular).
"""

DOM_SCANNER_JS = r"""
(function() {
  function isVisible(el) {
    if (!el) return false;
    var style = window.getComputedStyle(el);
    if (!style || style.display === 'none' || style.visibility === 'hidden' || parseFloat(style.opacity) === 0) {
      return false;
    }
    var rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  }

  function cssEscapeIdent(str) {
    if (window.CSS && typeof window.CSS.escape === 'function') {
      return window.CSS.escape(str);
    }
    return String(str).replace(/([ !"#$%&'()*+,.\/:;<=>?@[\\\]^`{|}~])/g, '\\$1');
  }

  function buildSelector(el) {
    if (el.id) {
      var idSel = '#' + cssEscapeIdent(el.id);
      try {
        if (document.querySelectorAll(idSel).length === 1) return idSel;
      } catch (e) {}
    }
    if (el.name) {
      var nameSel = el.tagName.toLowerCase() + '[name="' + String(el.name).replace(/"/g, '\\"') + '"]';
      try {
        if (document.querySelectorAll(nameSel).length === 1) return nameSel;
      } catch (e) {}
    }
    var parts = [];
    var cur = el;
    while (cur && cur.nodeType === 1 && cur !== document.body) {
      var tag = cur.tagName.toLowerCase();
      var sibs = cur.parentNode ? Array.prototype.filter.call(cur.parentNode.children, function(c) {
        return c.tagName === cur.tagName;
      }) : [];
      if (sibs.length > 1) {
        var idx = sibs.indexOf(cur) + 1;
        tag += ':nth-of-type(' + idx + ')';
      }
      parts.unshift(tag);
      var candidate = parts.join(' > ');
      try {
        if (document.querySelectorAll(candidate).length === 1) return candidate;
      } catch (e) {}
      cur = cur.parentNode;
    }
    return parts.join(' > ');
  }

  function cleanText(t) {
    return String(t || '').replace(/\s+/g, ' ').trim();
  }

  function findLabel(el) {
    if (el.id) {
      var lbl = document.querySelector('label[for="' + String(el.id).replace(/"/g, '\\"') + '"]');
      if (lbl && cleanText(lbl.innerText)) return cleanText(lbl.innerText);
    }
    var parentLbl = el.closest('label');
    if (parentLbl) {
      var clone = parentLbl.cloneNode(true);
      Array.prototype.forEach.call(clone.querySelectorAll('input,select,textarea'), function(n) { n.remove(); });
      if (cleanText(clone.innerText)) return cleanText(clone.innerText);
    }
    var ariaLblBy = el.getAttribute('aria-labelledby');
    if (ariaLblBy) {
      var ref = document.getElementById(ariaLblBy);
      if (ref && cleanText(ref.innerText)) return cleanText(ref.innerText);
    }
    if (el.getAttribute('aria-label')) return cleanText(el.getAttribute('aria-label'));

    // Busca rótulo irmão anterior ou célula de tabela anterior (muito comum em prefeituras)
    var prev = el.previousElementSibling;
    if (prev && ['LABEL', 'SPAN', 'STRONG', 'B', 'P', 'DIV'].indexOf(prev.tagName) !== -1) {
      var pt = cleanText(prev.innerText);
      if (pt && pt.length <= 90) return pt;
    }
    // Layout Bootstrap (ex.: TJRJ): <div class="row"><label class="col-...">CPF/CNPJ</label><div class="col-..."><input></div></div>
    if (el.parentElement && el.parentElement.previousElementSibling) {
      var pPrev = el.parentElement.previousElementSibling;
      if (['LABEL', 'SPAN', 'STRONG', 'B', 'DIV', 'TD', 'TH'].indexOf(pPrev.tagName) !== -1) {
        var ppt = cleanText(pPrev.innerText);
        if (ppt && ppt.length <= 60 && !pPrev.querySelector('input,select,textarea')) return ppt;
      }
    }
    var td = el.closest('td');
    if (td && td.previousElementSibling) {
      var cellTxt = cleanText(td.previousElementSibling.innerText);
      if (cellTxt && cellTxt.length <= 90) return cellTxt;
    }
    var formGroup = el.closest('mat-form-field, .mat-form-field, .mat-mdc-form-field, .form-group, .field, .input-group, .form-field');
    if (formGroup) {
      var fgLabels = formGroup.querySelectorAll('mat-label, .mat-label, .mat-form-field-label, .mat-mdc-floating-label, .mdc-floating-label, label');
      for (var fli = 0; fli < fgLabels.length; fli++) {
        var fgLabel = fgLabels[fli];
        if (fgLabel.querySelector('input[type="checkbox"], input[type="radio"]')) continue;
        var fgt = cleanText(fgLabel.innerText);
        if (fgt && fgt.length <= 90) return fgt;
      }
    }
    return cleanText(el.getAttribute('placeholder') || el.getAttribute('title') || el.name || el.id || '');
  }

  var ignoredTypes = { hidden: 1, submit: 1, button: 1, reset: 1, image: 1, file: 1 };
  var nodes = document.querySelectorAll('input, select, textarea');
  var results = [];

  for (var i = 0; i < nodes.length; i++) {
    var el = nodes[i];
    if (el.disabled) continue;
    var tag = el.tagName.toLowerCase();
    var type = tag === 'input' ? (el.getAttribute('type') || 'text').toLowerCase() : tag;
    if (ignoredTypes[type]) continue;
    if (!isVisible(el)) continue;

    var options = [];
    if (tag === 'select') {
      var maxOpts = Math.min(el.options.length, 40);
      for (var j = 0; j < maxOpts; j++) {
        options.push({
          value: el.options[j].value,
          text: cleanText(el.options[j].text)
        });
      }
    }

    results.push({
      selector: buildSelector(el),
      tag: tag,
      type: type,
      name: el.name || '',
      id: el.id || '',
      label: findLabel(el),
      placeholder: cleanText(el.getAttribute('placeholder') || ''),
      aria_label: cleanText(el.getAttribute('aria-label') || ''),
      maxlength: el.maxLength > 0 ? el.maxLength : null,
      readonly: !!el.readOnly,
      current_value: type === 'checkbox' ? (el.checked ? 'true' : 'false') : String(el.value || ''),
      options: options
    });
  }
  return results;
})();
"""


DOM_FILLER_JS = r"""
(function(items) {
  function norm(s) {
    return String(s || '')
      .normalize('NFD')
      .replace(/[\u0300-\u036f]/g, '')
      .toLowerCase()
      .replace(/\s+/g, ' ')
      .trim();
  }

  function toIsoDate(val) {
    var m = String(val || '').trim().match(/^(\d{2})\/(\d{2})\/(\d{4})$/);
    if (m) return m[3] + '-' + m[2] + '-' + m[1];
    return String(val || '').trim();
  }

  function setNativeValue(el, value) {
    var proto = el.tagName === 'TEXTAREA'
      ? window.HTMLTextAreaElement.prototype
      : el.tagName === 'SELECT'
        ? window.HTMLSelectElement.prototype
        : window.HTMLInputElement.prototype;
    var desc = Object.getOwnPropertyDescriptor(proto, 'value');
    if (desc && typeof desc.set === 'function') {
      desc.set.call(el, value);
    } else {
      el.value = value;
    }
  }

  function highlight(el, ok) {
    try {
      var prevShadow = el.style.boxShadow;
      var prevTransition = el.style.transition;
      el.style.transition = 'box-shadow 0.25s ease';
      el.style.boxShadow = ok ? '0 0 0 2px #3b82f6' : '0 0 0 2px #ef4444';
      setTimeout(function() {
        el.style.boxShadow = prevShadow;
        el.style.transition = prevTransition;
      }, 2400);
    } catch (e) {}
  }

  var filled = [];
  var failed = [];

  for (var i = 0; i < items.length; i++) {
    var item = items[i];
    var selector = item.selector || '';
    var value = item.value === undefined || item.value === null ? '' : String(item.value);
    var el = null;
    try {
      el = document.querySelector(selector);
    } catch (e) {
      failed.push({ selector: selector, label: item.label || selector, error: 'Seletor inválido' });
      continue;
    }
    if (!el) {
      failed.push({ selector: selector, label: item.label || selector, error: 'Campo não encontrado na página' });
      continue;
    }

    try {
      var tag = el.tagName.toLowerCase();
      var type = tag === 'input' ? (el.getAttribute('type') || 'text').toLowerCase() : tag;

      el.scrollIntoView({ behavior: 'auto', block: 'center' });
      el.focus();

      if (tag === 'select') {
        var targetN = norm(value);
        var matchedOpt = null;
        for (var j = 0; j < el.options.length; j++) {
          var opt = el.options[j];
          if (norm(opt.text) === targetN || norm(opt.value) === targetN) {
            matchedOpt = opt;
            break;
          }
        }
        if (!matchedOpt && targetN) {
          for (var k = 0; k < el.options.length; k++) {
            var opt2 = el.options[k];
            if (norm(opt2.text).indexOf(targetN) !== -1 || (targetN.length >= 3 && targetN.indexOf(norm(opt2.text)) !== -1 && norm(opt2.text).length >= 2)) {
              matchedOpt = opt2;
              break;
            }
          }
        }
        if (matchedOpt) {
          setNativeValue(el, matchedOpt.value);
          el.dispatchEvent(new Event('input', { bubbles: true }));
          el.dispatchEvent(new Event('change', { bubbles: true }));
          el.dispatchEvent(new Event('blur', { bubbles: true }));
          highlight(el, true);
          filled.push({ selector: selector, label: item.label || selector, value: matchedOpt.text });
        } else {
          highlight(el, false);
          failed.push({ selector: selector, label: item.label || selector, error: 'Opção não encontrada: ' + value });
        }
      } else if (type === 'checkbox') {
        var wantChecked = ['true', '1', 'sim', 'yes', 'on'].indexOf(norm(value)) !== -1;
        if (el.checked !== wantChecked) {
          el.click();
        }
        el.dispatchEvent(new Event('change', { bubbles: true }));
        highlight(el, true);
        filled.push({ selector: selector, label: item.label || selector, value: wantChecked ? 'Marcado' : 'Desmarcado' });
      } else {
        if (el.readOnly) {
          el.removeAttribute('readonly');
        }
        var finalVal = type === 'date' ? toIsoDate(value) : value;
        setNativeValue(el, finalVal);
        el.dispatchEvent(new Event('input', { bubbles: true }));
        el.dispatchEvent(new Event('change', { bubbles: true }));
        el.dispatchEvent(new Event('blur', { bubbles: true }));
        highlight(el, true);
        filled.push({ selector: selector, label: item.label || selector, value: finalVal });
      }
    } catch (err) {
      highlight(el, false);
      failed.push({ selector: selector, label: item.label || selector, error: String(err) });
    }
  }

  return { filled: filled, failed: failed };
})
"""


DOM_CAPTCHA_CHECK_JS = r"""
(function() {
  var indicators = [
    { sel: 'iframe[src*="recaptcha/api2/anchor"], iframe[src*="recaptcha/api2/bframe"], .g-recaptcha:not([data-size="invisible"])', reason: 'reCAPTCHA interativo detectado na página' },
    { sel: 'iframe[src*="hcaptcha"], .h-captcha', reason: 'hCaptcha detectado na página' },
    { sel: 'iframe[src*="challenges.cloudflare.com"], .cf-turnstile', reason: 'Verificação Cloudflare Turnstile detectada' },
    { sel: 'img[src*="captcha" i], input[name*="captcha" i], input[id*="captcha" i]', reason: 'Campo de imagem CAPTCHA detectado na página' }
  ];
  for (var i = 0; i < indicators.length; i++) {
    var nodes = document.querySelectorAll(indicators[i].sel);
    for (var j = 0; j < nodes.length; j++) {
      var el = nodes[j];
      if (el.closest && el.closest('.grecaptcha-badge')) continue;
      var st = window.getComputedStyle(el);
      var rect = el.getBoundingClientRect();
      if (st && st.display !== 'none' && st.visibility !== 'hidden' && rect.width > 10 && rect.height > 10) {
        return { detected: true, reason: indicators[i].reason };
      }
    }
  }
  return { detected: false, reason: '' };
})();
"""


DOM_PRESET_STEP_JS = r"""
(function(step) {
  function norm(s) {
    return String(s || '')
      .normalize('NFD')
      .replace(/[\u0300-\u036f]/g, '')
      .toLowerCase()
      .replace(/\s+/g, ' ')
      .trim();
  }

  function isVisible(el) {
    if (!el) return false;
    var st = window.getComputedStyle(el);
    if (!st || st.display === 'none' || st.visibility === 'hidden' || parseFloat(st.opacity) === 0) return false;
    var r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  }

  function setNativeValue(el, value) {
    var proto = el.tagName === 'TEXTAREA'
      ? window.HTMLTextAreaElement.prototype
      : el.tagName === 'SELECT'
        ? window.HTMLSelectElement.prototype
        : window.HTMLInputElement.prototype;
    var desc = Object.getOwnPropertyDescriptor(proto, 'value');
    if (desc && typeof desc.set === 'function') desc.set.call(el, value);
    else el.value = value;
  }

  function getFieldLabelText(el) {
    var parts = [];
    if (el.id) {
      var lbl = document.querySelector('label[for="' + String(el.id).replace(/"/g, '\\"') + '"]');
      if (lbl) parts.push(lbl.innerText);
    }
    var fg = el.closest('mat-form-field, .mat-form-field, .mat-mdc-form-field, .form-group, .field, .input-group') || (el.parentElement ? el.parentElement.closest('div') : null);
    if (fg) {
      var fl = fg.querySelector('mat-label, .mat-label, .mat-form-field-label, .mat-mdc-floating-label, .mdc-floating-label, label');
      if (fl) parts.push(fl.innerText);
    }
    if (el.getAttribute('aria-label')) parts.push(el.getAttribute('aria-label'));
    if (el.getAttribute('placeholder')) parts.push(el.getAttribute('placeholder'));
    if (el.name) parts.push(el.name);
    if (el.id) parts.push(el.id);
    return norm(parts.join(' '));
  }

  var action = step.action || '';
  var targetLabel = norm(step.label_contains || '');
  var targetOpt = norm(step.option_text || '');

  // 1. Abrir dropdown customizado (mat-select / combobox) ou selecionar <select> nativo
  if (action === 'select_dropdown') {
    var candidates = document.querySelectorAll('select, mat-select, [role="combobox"], .mat-select, .mat-mdc-select');
    for (var i = 0; i < candidates.length; i++) {
      var el = candidates[i];
      if (!isVisible(el)) continue;
      var txt = getFieldLabelText(el) + ' ' + norm(el.innerText);
      if (targetLabel && txt.indexOf(targetLabel) === -1) continue;

      if (el.tagName.toLowerCase() === 'select') {
        for (var j = 0; j < el.options.length; j++) {
          var o = el.options[j];
          if (norm(o.text) === targetOpt || norm(o.text).indexOf(targetOpt) !== -1) {
            setNativeValue(el, o.value);
            el.dispatchEvent(new Event('input', { bubbles: true }));
            el.dispatchEvent(new Event('change', { bubbles: true }));
            el.dispatchEvent(new Event('blur', { bubbles: true }));
            return { ok: true, mode: 'native_select', matched: o.text };
          }
        }
      } else {
        // Dropdown customizado (Angular Material mat-select, PrimeNG, etc.) -> clica para abrir overlay
        el.scrollIntoView({ behavior: 'auto', block: 'center' });
        el.click();
        return { ok: true, mode: 'opened_custom_dropdown' };
      }
    }
    return { ok: false, error: 'Dropdown não encontrado: ' + (step.label_contains || '') };
  }

  // 2. Clicar em uma opção aberta no overlay (mat-option, role="option", radio/label)
  if (action === 'pick_option') {
    var optNodes = document.querySelectorAll('mat-option, .mat-option, .mat-mdc-option, [role="option"], .p-dropdown-item, .ng-option, .dropdown-item, li');
    for (var k = 0; k < optNodes.length; k++) {
      var op = optNodes[k];
      if (!isVisible(op)) continue;
      var otxt = norm(op.innerText);
      if (otxt === targetOpt || (targetOpt && otxt.indexOf(targetOpt) !== -1)) {
        op.scrollIntoView({ behavior: 'auto', block: 'center' });
        op.click();
        return { ok: true, matched: op.innerText.trim() };
      }
    }
    // Fallback: radio button, label ou botão com o texto desejado
    var clickables = document.querySelectorAll('label, button, mat-radio-button, .mat-radio-button, .mat-mdc-radio-button, [role="radio"]');
    for (var m = 0; m < clickables.length; m++) {
      var c = clickables[m];
      if (!isVisible(c)) continue;
      var ctxt = norm(c.innerText);
      if (ctxt === targetOpt || (targetOpt && ctxt.indexOf(targetOpt) !== -1 && ctxt.length <= targetOpt.length + 25)) {
        c.scrollIntoView({ behavior: 'auto', block: 'center' });
        c.click();
        return { ok: true, matched: c.innerText.trim() };
      }
    }
    return { ok: false, error: 'Opção não encontrada: ' + (step.option_text || '') };
  }

  // 3. Preencher campo por rótulo (útil para campos que aparecem dinamicamente após clique anterior)
  if (action === 'fill_by_label') {
    var val = step.value === undefined || step.value === null ? '' : String(step.value);
    if (!val) return { ok: false, error: 'Valor vazio' };
    var inputs = document.querySelectorAll('input, textarea');
    for (var n = 0; n < inputs.length; n++) {
      var inp = inputs[n];
      if (!isVisible(inp) || inp.disabled) continue;
      var itype = (inp.getAttribute('type') || 'text').toLowerCase();
      if (['hidden', 'submit', 'button', 'checkbox', 'radio', 'file'].indexOf(itype) !== -1) continue;
      var ilbl = getFieldLabelText(inp);
      if (targetLabel && ilbl.indexOf(targetLabel) !== -1) {
        if (inp.readOnly) inp.removeAttribute('readonly');
        inp.focus();
        setNativeValue(inp, val);
        inp.dispatchEvent(new Event('input', { bubbles: true }));
        inp.dispatchEvent(new Event('change', { bubbles: true }));
        inp.dispatchEvent(new Event('blur', { bubbles: true }));
        return { ok: true, matched: ilbl, value: val };
      }
    }
    return { ok: false, error: 'Campo dinâmico não encontrado: ' + (step.label_contains || '') };
  }

  // 4. Clicar em card, link ou botão por texto (ex.: "RJ/Capital", "Ações Cíveis", "Fazendárias")
  if (action === 'click_text') {
    var wanted = norm(step.text || step.option_text || '');
    if (!wanted) return { ok: false, error: 'Texto alvo vazio' };
    var elems = document.querySelectorAll('a, button, [role="button"], .card, .list-group-item, div, span, p, li, h1, h2, h3, h4');
    var best = null;
    var bestLen = 999999;
    for (var q = 0; q < elems.length; q++) {
      var cand = elems[q];
      if (!isVisible(cand)) continue;
      var ctxt = norm(cand.innerText);
      if (!ctxt || ctxt.length > 80) continue;
      if (ctxt === wanted || ctxt.indexOf(wanted) !== -1) {
        if (ctxt.length < bestLen) {
          best = cand;
          bestLen = ctxt.length;
        }
      }
    }
    if (best) {
      var clickable = best.closest('a, button, [onclick], [role="button"], .card, .list-group-item') || best;
      clickable.scrollIntoView({ behavior: 'auto', block: 'center' });
      clickable.click();
      return { ok: true, matched: best.innerText.trim() };
    }
    return { ok: false, error: 'Card ou botão não encontrado: ' + (step.text || step.option_text || '') };
  }

  return { ok: false, error: 'Ação desconhecida: ' + action };
})
"""
