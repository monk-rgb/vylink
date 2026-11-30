/* Vycard - small progressive enhancements.
   Everything here is optional: the site works with JavaScript switched off. */
(function () {
  'use strict';

  /* ---------- mobile menu --------------------------------------------------- */
  var toggle = document.querySelector('[data-nav-toggle]');
  if (toggle) {
    toggle.addEventListener('click', function () {
      var open = document.querySelector('.nav').classList.toggle('is-open');
      toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
    });
  }

  /* ---------- copy to clipboard ------------------------------------------- */
  function copyText(text, button, label) {
    var reset = function () {
      if (!button) return;
      button.textContent = label;
    };
    var done = function () {
      if (!button) return;
      button.textContent = 'Copied';
      setTimeout(reset, 1800);
    };
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(text).then(done).catch(function () {
        window.prompt('Copy this link:', text);
        reset();
      });
    } else {
      window.prompt('Copy this link:', text);
    }
  }

  document.querySelectorAll('[data-copy]').forEach(function (button) {
    var label = button.dataset.copyLabel || button.textContent.trim();
    button.addEventListener('click', function () {
      copyText(button.dataset.copy || '', button.tagName === 'BUTTON' ? button : null, label);
    });
  });

  /* ---------- drag-and-drop link ordering -------------------------------- */
  var list = document.querySelector('[data-sortable]');
  if (list) {
    var endpoint = list.dataset.endpoint;
    var token = list.dataset.token;
    var pointerDrag = null;

    var rows = function () {
      return Array.prototype.slice.call(list.querySelectorAll('.link-row'));
    };

    var saveOrder = function () {
      var order = rows().map(function (row) { return Number(row.dataset.linkId); });
      list.classList.remove('is-error');
      fetch(endpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': token },
        body: JSON.stringify({ order: order, csrf_token: token })
      }).then(function (response) {
        if (!response.ok) throw new Error('save failed');
        list.classList.add('is-saved');
        setTimeout(function () { list.classList.remove('is-saved'); }, 1400);
      }).catch(function () {
        list.classList.add('is-error');
      });
    };

    function onPointerMove(event) {
      if (!pointerDrag) return;
      var row = pointerDrag.row;
      if (!pointerDrag.moved) {
        if (Math.abs(event.clientY - pointerDrag.oy) < 3) return;
        pointerDrag.moved = true;
        var box = row.getBoundingClientRect();
        pointerDrag.grabOffset = event.clientY - box.top;
        row.style.width = box.width + 'px';
        row.style.height = box.height + 'px';
        row.classList.add('is-lifted');
      }
      event.preventDefault();

      /* Where the top of the row should be, in page terms, for the pointer. */
      var desiredTop = event.clientY - pointerDrag.grabOffset;
      var rowHeight = row.offsetHeight;

      /* Move it in the DOM first, then translate it so it sits exactly under
         the pointer. Measuring after the insert keeps the row from drifting. */
      row.style.transform = 'none';
      var others = rows().filter(function (other) { return other !== row; });
      var before = null;
      for (var i = 0; i < others.length; i += 1) {
        var otherBox = others[i].getBoundingClientRect();
        if (desiredTop + rowHeight / 2 < otherBox.top + otherBox.height / 2) {
          before = others[i];
          break;
        }
      }
      if (before) list.insertBefore(row, before);
      else list.appendChild(row);

      row.style.transform = 'none';
      var baseTop = row.getBoundingClientRect().top;
      row.style.transform = 'translateY(' + Math.round(desiredTop - baseTop) + 'px)';
    }

    function endPointerDrag() {
      if (!pointerDrag) return;
      var row = pointerDrag.row;
      var moved = pointerDrag.moved;
      pointerDrag = null;
      window.removeEventListener('pointermove', onPointerMove);
      window.removeEventListener('pointerup', endPointerDrag);
      window.removeEventListener('pointercancel', endPointerDrag);
      row.classList.remove('is-dragging', 'is-lifted');
      row.style.transform = '';
      row.style.width = '';
      row.style.height = '';
      list.classList.remove('is-sorting');
      if (moved) saveOrder();
    }

    function startPointerDrag(event) {
      var handle = event.target.closest('.drag-handle');
      if (!handle) return;
      if (event.pointerType === 'mouse' && event.button !== 0) return;
      var row = handle.closest('.link-row');
      if (!row) return;
      event.preventDefault();
      var box = row.getBoundingClientRect();
      pointerDrag = {
        row: row,
        oy: event.clientY,
        centre: box.top + box.height / 2,
        shift: 0,
        moved: false
      };
      row.classList.add('is-dragging');
      list.classList.add('is-sorting');
      window.addEventListener('pointermove', onPointerMove, { passive: false });
      window.addEventListener('pointerup', endPointerDrag);
      window.addEventListener('pointercancel', endPointerDrag);
    }

    list.addEventListener('pointerdown', startPointerDrag);
    list.addEventListener('mousedown', function (event) {
      if (!event.target.closest('.drag-handle')) return;
      event.preventDefault();
    });

    /* Keyboard alternative: focus a handle and press the arrow keys. */
    list.addEventListener('keydown', function (event) {
      var handle = event.target.closest('.drag-handle');
      if (!handle) return;
      var row = handle.closest('.link-row');
      var move = event.key === 'ArrowUp' ? -1 : event.key === 'ArrowDown' ? 1 : 0;
      if (!move) return;
      event.preventDefault();
      var all = rows();
      var index = all.indexOf(row);
      var swapWith = all[index + move];
      if (!swapWith) return;
      if (move < 0) list.insertBefore(row, swapWith);
      else list.insertBefore(swapWith, row);
      handle.focus();
      saveOrder();
    });

    list.querySelectorAll('.drag-handle').forEach(function (handle) {
      handle.setAttribute('role', 'button');
      handle.setAttribute('tabindex', '0');
      handle.setAttribute('title', 'Drag to reorder, or use the arrow keys');
    });
  }

  /* ---------- help bot (Ask Vycard) -------------------------------------- */
  var widget = document.querySelector('[data-chatbot]');
  if (!widget) return;

  var panel = widget.querySelector('#chatPanel');
  var log = widget.querySelector('#chatLog');
  var form = widget.querySelector('#chatForm');
  var input = widget.querySelector('#chatInput');
  var suggestions = widget.querySelector('#chatSuggestions');
  var openButton = widget.querySelector('[data-chat-open]');
  var closeButton = widget.querySelector('[data-chat-close]');
  var history = [];
  var asking = false;

  function bubble(kind, html) {
    var node = document.createElement('div');
    node.className = 'chat-msg ' + kind;
    node.innerHTML = html;
    log.appendChild(node);
    log.scrollTop = log.scrollHeight;
    return node;
  }

  function escapeHtml(text) {
    var el = document.createElement('div');
    el.textContent = text;
    return el.innerHTML;
  }

  function setSuggestions(items) {
    suggestions.innerHTML = '';
    (items || []).forEach(function (question) {
      var chip = document.createElement('button');
      chip.type = 'button';
      chip.textContent = question;
      chip.addEventListener('click', function () { ask(question, true); });
      suggestions.appendChild(chip);
    });
  }

  function render(answer) {
    var node = bubble('bot', '');
    var body = escapeHtml(answer.reply || '')
      .replace(/&lt;b&gt;/g, '<b>').replace(/&lt;\/b&gt;/g, '</b>')
      .replace(/&lt;code&gt;/g, '<code>').replace(/&lt;\/code&gt;/g, '</code>');
    var html = '<p>' + body + '</p>';
    if (answer.bullets && answer.bullets.length) {
      html += '<ul>' + answer.bullets.map(function (item) { return '<li>' + item + '</li>'; }).join('') + '</ul>';
    }
    if (answer.actions && answer.actions.length) {
      html += '<div class="chat-actions">' + answer.actions.map(function (action) {
        return '<a class="chat-action' + (action.kind === 'ghost' ? ' ghost' : '') + '" href="' + action.href + '">' + escapeHtml(action.label) + '</a>';
      }).join('') + '</div>';
    }
    node.innerHTML = html;
    log.scrollTop = log.scrollHeight;
    setSuggestions(answer.followups && answer.followups.length ? answer.followups : answer.suggestions);
  }

  function ask(text, fromChip) {
    var question = (text || '').trim();
    if (!question || asking) return;
    bubble('me', escapeHtml(question));
    if (!fromChip) input.value = '';
    asking = true;
    suggestions.innerHTML = '';
    var thinking = bubble('bot typing', '<span></span><span></span><span></span>');
    var recent = history.slice(-4);
    history.push(question);

    fetch('/api/chat', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ message: question, history: recent })
    }).then(function (response) {
      if (!response.ok) throw new Error('status ' + response.status);
      return response.json();
    }).then(function (answer) {
      thinking.remove();
      render(answer);
    }).catch(function () {
      thinking.remove();
      bubble('bot', '<p>I could not reach the server just then. Check your connection and try again.</p>');
    }).then(function () {
      asking = false;
      input.focus();
    });
  }

  function open() {
    panel.hidden = false;
    widget.classList.add('is-open');
    openButton.setAttribute('aria-expanded', 'true');
    if (!log.children.length) {
      bubble('bot', '<p>Hi! I am the Vycard helper. Ask me how pages, links, photos, I-cards, QR sharing or contacts work.</p>');
      setSuggestions(['What is an I-card?', 'How do I share my card with a QR code?', 'How do I add a link?', 'How do I save a contact?']);
    }
    input.focus();
  }

  function close() {
    panel.hidden = true;
    widget.classList.remove('is-open');
    openButton.setAttribute('aria-expanded', 'false');
    openButton.focus();
  }

  openButton.addEventListener('click', function () {
    if (panel.hidden) open();
    else close();
  });
  closeButton.addEventListener('click', close);
  document.addEventListener('keydown', function (event) {
    if (event.key === 'Escape' && !panel.hidden) close();
  });
  form.addEventListener('submit', function (event) {
    event.preventDefault();
    ask(input.value);
  });
})();