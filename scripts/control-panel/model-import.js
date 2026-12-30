(function (root) {
  'use strict';

  // Import data through the fixed local adapters. This module never reads a
  // weight File into JavaScript memory or selects the model in the create form.
  const MAX_FILE_BYTES = 10000000000;
  const ID = /^[a-z0-9][a-z0-9-]{1,79}$/;
  let current = null;
  let active = false;

  function node(tag, className, text) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined) element.textContent = text;
    return element;
  }

  function compatible(item) {
    if (item.adapter === 'comfy_image' && item.architecture === 'sdxl') {
      return { family: 'image', role: 'checkpoint', extension: '.safetensors' };
    }
    if (item.adapter === 'ollama' && item.kinds?.includes('text')) {
      return { family: 'text', role: 'model', extension: '.gguf' };
    }
    return null;
  }

  async function request(url, body, raw = false) {
    const response = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': raw ? 'application/octet-stream' : 'application/json' },
      body: raw ? body : JSON.stringify(body),
    });
    const value = await response.json();
    if (!response.ok) throw Error(value.error || response.statusText || 'Import request failed.');
    return value;
  }

  function destroy() {
    if (!current) return;
    current.alive = false;
    current.readVersion++;
    current.file = null;
    current.dialog?.removeEventListener('cancel', current.cancelHandler);
    current = null;
    // Accepted uploads/commits continue. Their own captured operation settles
    // and releases locks; navigating away never cancels registration halfway.
  }

  function mount(body, options = {}) {
    destroy();
    const catalog = options.catalog || { models: [], defaults: {} };
    const models = catalog.models || [];
    const templates = models.filter(item => compatible(item));
    const view = {
      alive: true, readVersion: 0, file: null, reading: false,
      expectedFile: null, manifestError: false, commitUncertain: false,
      completed: false, idEdited: false,
      dialog: document.querySelector('#model-dialog'),
    };
    current = view;
    const isCurrent = () => current === view && view.alive;
    const blocked = () => active || options.isBusy?.() === true;
    const holder = node('section', 'model-import');
    holder.append(
      node('p', 'model-import-intro', 'Weights are the pretrained numbers a model learned. Add an already-downloaded, compatible model file to your library here.'),
      node('p', 'hint', 'Studio copies and validates the file in managed storage. Your original stays unchanged. This does not download, train or convert a model.'),
    );
    body.append(holder);

    if (!templates.length) {
      holder.append(node('p', 'hint error', 'No compatible import presets are registered. Other model families need a reviewed adapter.'));
      return;
    }

    const fields = node('div', 'model-import-fields');
    const familyLabel = node('label', '', 'Model type');
    const family = node('select');
    family.name = 'import_family';
    for (const [value, title] of [['text', 'Text model (GGUF)'], ['image', 'Image model (SDXL)']]) {
      if (!templates.some(item => compatible(item).family === value)) continue;
      const option = node('option', '', title);
      option.value = value;
      family.append(option);
    }
    family.value = templates.some(item => compatible(item).family === 'text') ? 'text' : 'image';
    familyLabel.append(family);

    const presetLabel = node('label', '', 'Compatible preset');
    const preset = node('select');
    preset.name = 'import_template';
    presetLabel.append(preset);
    const support = node('p', 'hint model-import-support');
    const nameLabel = node('label', '', 'Model name');
    const name = node('input');
    name.type = 'text'; name.name = 'import_name'; name.maxLength = 150;
    name.autocomplete = 'off'; name.required = true;
    nameLabel.append(name);
    const licenseLabel = node('label', '', 'Model license');
    const license = node('input');
    license.type = 'text'; license.name = 'import_license'; license.maxLength = 1000;
    license.autocomplete = 'off'; license.required = true;
    licenseLabel.append(license, node('span', 'hint', 'Enter the license supplied by the model publisher. Check that it permits your intended use.'));
    fields.append(familyLabel, presetLabel, support, nameLabel, licenseLabel);
    holder.append(fields);

    const dropzone = node('label', 'model-import-dropzone');
    const fileCaption = node('span', '', 'Drop a weight file or browse');
    const weights = node('input');
    weights.type = 'file'; weights.name = 'import_weights'; weights.multiple = false;
    dropzone.append(fileCaption, weights);
    const fileSummary = node('p', 'hint model-import-file-summary', 'No file selected.');
    holder.append(dropzone, fileSummary);

    const advanced = node('details', 'model-import-advanced');
    advanced.append(node('summary', '', 'Advanced options'));
    const idLabel = node('label', '', 'Library ID');
    const identifier = node('input');
    identifier.type = 'text'; identifier.name = 'import_id'; identifier.maxLength = 80;
    identifier.autocomplete = 'off'; idLabel.append(identifier);
    const idNote = node('p', 'hint model-import-id-note', 'Suggested from the model name. Existing library entries are never overwritten.');
    const descriptionLabel = node('label', '', 'Description (optional)');
    const description = node('textarea');
    description.name = 'import_description'; description.maxLength = 2000;
    descriptionLabel.append(description);
    const manifestLabel = node('label', '', 'Existing model pack (optional JSON)');
    const manifest = node('input');
    manifest.type = 'file'; manifest.accept = '.json'; manifest.name = 'import_manifest';
    manifestLabel.append(manifest, node('span', 'hint', 'A compatible pack fills in this form. Select its matching weight file in this form; JSON cannot add adapters or execute code.'));
    advanced.append(idLabel, idNote, descriptionLabel, manifestLabel);
    holder.append(advanced);

    const actions = node('div', 'model-import-actions');
    const submit = node('button', 'secondary', 'Add model');
    submit.type = 'button'; submit.disabled = true;
    const message = node('p', 'hint model-import-status');
    message.setAttribute('role', 'status');
    message.setAttribute('aria-live', 'polite');
    actions.append(submit);
    holder.append(actions, message,
      node('p', 'hint', 'Maximum 10 GB per file; keep at least 75 GiB free on the Studio drive. Other architectures and component bundles need a reviewed adapter. Imported models are not automatically run or certified.'));

    function tell(text, type = '') {
      if (!isCurrent()) return;
      message.textContent = text;
      message.className = 'hint model-import-status' + (type ? ' ' + type : '');
    }

    function selectedTemplate() { return templates.find(item => item.id === preset.value); }
    function selectedSpec() { return compatible(selectedTemplate() || {}); }
    function suggestedId(value) {
      let base = value.normalize('NFKD').replace(/[\u0300-\u036f]/g, '').toLowerCase()
        .replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 80).replace(/-+$/g, '');
      if (!base) base = 'local-model';
      if (base.length === 1) base += '-model';
      let candidate = base, suffix = 2;
      while (models.some(item => item.id === candidate)) {
        const ending = '-' + suffix++;
        candidate = base.slice(0, 80 - ending.length).replace(/-+$/g, '') + ending;
      }
      return candidate;
    }

    function fileError(file) {
      const spec = selectedSpec();
      if (!spec) return 'Choose a compatible preset.';
      if (!file || typeof file.name !== 'string') return 'Choose one compatible weight file.';
      if (!Number.isSafeInteger(file.size) || file.size < 32 || file.size > MAX_FILE_BYTES) {
        return 'Choose a weight file between 32 bytes and 10 GB.';
      }
      if (!file.name.toLowerCase().endsWith(spec.extension)) return 'This preset requires a ' + spec.extension + ' file.';
      if (view.expectedFile && (view.expectedFile.name !== file.name || view.expectedFile.role !== spec.role)) {
        return 'Choose the weight file named in the model pack: ' + view.expectedFile.name + '.';
      }
      return '';
    }

    function validationError() {
      if (view.commitUncertain) return 'Check the model library before starting another import.';
      if (view.completed) return 'This model was already added. Open a new import for another model.';
      if (view.reading) return 'Reading the model pack…';
      if (view.manifestError) return 'Fix the model pack or edit the form to continue without it.';
      if (!selectedSpec()) return 'Choose a compatible preset.';
      if (!name.value.trim() || name.value.trim().length > 150) return 'Enter a model name (up to 150 characters).';
      if (!license.value.trim() || license.value.trim().length > 1000) return 'Enter the publisher’s model license (up to 1,000 characters).';
      if (!ID.test(identifier.value.trim())) return 'Use a library ID of 2–80 lowercase letters, numbers or hyphens.';
      if (models.some(item => item.id === identifier.value.trim())) return 'That library ID already exists. Choose a new ID.';
      if (description.value.length > 2000) return 'Keep the description within 2,000 characters.';
      return fileError(view.file);
    }

    function update() {
      if (!isCurrent()) return;
      submit.disabled = blocked() || !!validationError();
      if (view.file) {
        fileSummary.textContent = view.file.name + ' · ' + (view.file.size / 1024 ** 3).toFixed(2) + ' GiB';
      } else fileSummary.textContent = 'No file selected.';
    }

    function populatePresets(preferred) {
      preset.replaceChildren();
      const eligible = templates.filter(item => compatible(item).family === family.value);
      for (const item of eligible) {
        const option = node('option', '', item.name);
        option.value = item.id; preset.append(option);
      }
      const defaultId = catalog.defaults?.[family.value === 'text' ? 'text' : 'image'];
      preset.value = eligible.some(item => item.id === preferred) ? preferred :
        eligible.some(item => item.id === defaultId) ? defaultId : eligible[0]?.id || '';
      weights.accept = selectedSpec()?.extension || '';
      support.textContent = family.value === 'text'
        ? 'Single text-only GGUF v2/v3, up to 6B stored parameters. The preset supplies sampling controls and limits; it does not add image support. Studio validates the supported architecture before registration.'
        : 'Complete four-channel SDXL checkpoint, including text encoders and VAE. LoRA, UNet-only and other image architectures are not supported here. The preset supplies its inference controls and limits; review the steps and guidance for your checkpoint.';
    }

    function edit() {
      if (blocked()) return;
      view.manifestError = false;
      update();
    }
    name.oninput = () => {
      if (blocked()) return;
      if (!view.idEdited) identifier.value = name.value.trim() ? suggestedId(name.value.trim()) : '';
      edit();
    };
    identifier.oninput = () => { if (!blocked()) { view.idEdited = true; edit(); } };
    license.oninput = edit;
    description.oninput = edit;
    family.onchange = () => {
      if (blocked()) return;
      view.readVersion++; view.reading = false; manifest.value = '';
      view.expectedFile = null; view.manifestError = false; view.file = null; weights.value = '';
      populatePresets(); update(); tell('Choose the file for this model type.');
    };
    preset.onchange = () => {
      if (blocked()) return;
      view.readVersion++; view.reading = false; manifest.value = '';
      view.expectedFile = null; view.manifestError = false;
      weights.accept = selectedSpec()?.extension || '';
      update();
    };

    function chooseFiles(list) {
      if (blocked() || !isCurrent()) return;
      const files = Array.from(list || []);
      view.file = null;
      if (files.length !== 1) {
        weights.value = ''; update(); tell('Choose exactly one weight file for this import.', 'error'); return;
      }
      const problem = fileError(files[0]);
      if (problem) { weights.value = ''; update(); tell(problem, 'error'); return; }
      view.file = files[0]; update(); tell('Weight file selected. Review the name, license and compatible preset.');
    }
    weights.onchange = () => chooseFiles(weights.files);
    dropzone.ondragover = event => {
      event.preventDefault(); event.stopPropagation();
      if (!blocked()) dropzone.classList.add('is-dragging');
    };
    dropzone.ondragleave = () => dropzone.classList.remove('is-dragging');
    dropzone.ondrop = event => {
      event.preventDefault(); event.stopPropagation(); dropzone.classList.remove('is-dragging');
      chooseFiles(event.dataTransfer?.files);
    };

    manifest.onchange = async () => {
      if (blocked()) return;
      const file = manifest.files?.[0];
      if (!file) return;
      const version = ++view.readVersion;
      view.reading = true; update();
      try {
        if (manifest.files.length !== 1 || !file.name?.toLowerCase().endsWith('.json') || !Number.isSafeInteger(file.size) || file.size < 1 || file.size > 65536) throw Error('Choose one model pack JSON file no larger than 64 KiB.');
        const value = JSON.parse(await file.text());
        if (!isCurrent() || version !== view.readVersion) return;
        const allowed = ['template_id', 'id', 'name', 'license', 'description', 'files'];
        if (!value || typeof value !== 'object' || Array.isArray(value) || Object.keys(value).some(key => !allowed.includes(key))) throw Error('Use a compatible data-only model pack; commands, paths and extra fields are not accepted.');
        const template = templates.find(item => item.id === value.template_id);
        if (!template) throw Error('This model pack needs a supported text GGUF or full SDXL preset already in the library.');
        const spec = compatible(template);
        if (typeof value.id !== 'string' || !ID.test(value.id) || models.some(item => item.id === value.id)) throw Error('The model pack needs a valid, unused library ID.');
        if (typeof value.name !== 'string' || !value.name.trim() || value.name.trim().length > 150) throw Error('The model pack needs a name of up to 150 characters.');
        if (typeof value.license !== 'string' || !value.license.trim() || value.license.trim().length > 1000) throw Error('Record the publisher’s model license in the model pack.');
        if (value.description !== undefined && (typeof value.description !== 'string' || value.description.length > 2000)) throw Error('The model pack description must be text of up to 2,000 characters.');
        if (!Array.isArray(value.files) || value.files.length !== 1 || !value.files[0] ||
            Object.keys(value.files[0]).some(key => !['role', 'name'].includes(key)) ||
            value.files[0].role !== spec.role || typeof value.files[0].name !== 'string' ||
            !value.files[0].name || /[\\/]/.test(value.files[0].name) || !value.files[0].name.toLowerCase().endsWith(spec.extension)) {
          throw Error('The model pack must name one compatible weight file with the required role.');
        }
        family.value = spec.family; populatePresets(template.id);
        name.value = value.name.trim(); license.value = value.license.trim();
        identifier.value = value.id; view.idEdited = true;
        description.value = value.description || '';
        view.expectedFile = { role: spec.role, name: value.files[0].name };
        if (view.file && fileError(view.file)) { view.file = null; weights.value = ''; }
        view.manifestError = false;
        tell('Model pack loaded. Select its weight file and review the form.');
      } catch (error) {
        if (!isCurrent() || version !== view.readVersion) return;
        view.manifestError = true;
        tell(error.message, 'error');
      } finally {
        if (isCurrent() && version === view.readVersion) { view.reading = false; update(); }
      }
    };

    function lockControls() {
      const controls = new Set(holder.querySelectorAll('input,select,textarea,button'));
      for (const control of document.querySelector('#model-dialog-tabs')?.querySelectorAll('button') || []) controls.add(control);
      const close = document.querySelector('#model-dialog-close');
      if (close) controls.add(close);
      const saved = Array.from(controls, control => [control, control.disabled]);
      for (const [control] of saved) control.disabled = true;
      return () => { for (const [control, disabled] of saved) control.disabled = disabled; };
    }
    view.cancelHandler = event => { if (active) event.preventDefault(); };
    view.dialog?.addEventListener('cancel', view.cancelHandler);

    submit.onclick = async () => {
      if (blocked() || !isCurrent() || view.completed || view.commitUncertain) return;
      const problem = validationError();
      if (problem) { tell(problem, 'error'); return; }
      const file = view.file;
      const spec = selectedSpec();
      const payload = {
        id: identifier.value.trim(), name: name.value.trim(),
        license: license.value.trim(), description: description.value,
      };
      const templateId = preset.value;
      active = true;
      const unlock = lockControls();
      let session = null, commitAttempted = false, committed = false;
      try {
        tell('Preparing the compatible import…');
        const prepared = await request('/models/import/prepare', { template_id: templateId });
        session = prepared.id || prepared.session;
        if (typeof session !== 'string' || !session || !Array.isArray(prepared.roles) || prepared.roles.length !== 1 ||
            prepared.roles[0].role !== spec.role || prepared.roles[0].required !== true ||
            !Array.isArray(prepared.roles[0].extensions) || !prepared.roles[0].extensions.includes(spec.extension) ||
            !Number.isSafeInteger(prepared.max_file_bytes) || prepared.max_file_bytes < file.size || prepared.max_file_bytes > MAX_FILE_BYTES) {
          throw Error('The import requirements changed. No model was registered; reopen the import and try again.');
        }
        tell('Copying and validating the weight file… Large files can take several minutes.');
        const query = new URLSearchParams({ session, role: spec.role, name: file.name });
        await request('/model-files/upload?' + query, file, true);
        tell('Registering the model… Please keep this window open.');
        commitAttempted = true;
        await request('/models/import/commit', { session, ...payload });
        committed = true;
        view.completed = true; view.file = null;
        tell('Model added to the library. Select it for a future task when you are ready.', 'success');
        try {
          await options.onRegistered?.();
        } catch (error) {
          tell('Model added, but the library could not refresh. Reopen Model library to check it before importing again.', 'success');
        }
      } catch (error) {
        if (!commitAttempted && session) {
          try { await request('/models/import/release', { session }); } catch (_) { /* Preserve original failure; backend protects changed files. */ }
        }
        if (commitAttempted && !committed) {
          view.commitUncertain = true;
          tell('Registration did not confirm completion: ' + error.message + ' Check Model library before trying again. Files may be retained for safe recovery.', 'error');
        } else tell(error.message, 'error');
      } finally {
        active = false;
        unlock();
        if (isCurrent()) {
          if (view.completed) {
            weights.value = ''; fileSummary.textContent = 'Imported file registered.';
            for (const control of holder.querySelectorAll('input,select,textarea,button')) control.disabled = true;
          }
          update();
        }
      }
    };

    populatePresets();
    update();
  }

  root.StudioModelImport = { mount, destroy, isBusy: () => active };
})(typeof globalThis !== 'undefined' ? globalThis : this);
