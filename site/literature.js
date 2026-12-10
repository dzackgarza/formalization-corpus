(() => {
  const form = document.querySelector('#literature-form');
  const results = document.querySelector('#literature-results');
  const status = document.querySelector('#literature-status');
  const more = document.querySelector('#literature-more');
  let params, next, request;
  function element(tag, text) {
    const node = document.createElement(tag);
    node.textContent = text;
    return node;
  }
  async function load() {
    request?.abort();
    const controller = request = new AbortController();
    more.hidden = true;
    status.textContent = 'Searching…';
    try {
      const url = new URL('literature', new URL(API, location.href));
      url.search = params.toString();
      url.searchParams.set('offset', next);
      const response = await fetch(url, {signal: controller.signal});
      if (!response.ok) throw new Error('Lookup failed (' + response.status + ')');
      const page = await response.json();
      for (const hit of page.results) {
        const item = element('article', '');
        const annotation = hit.annotation;
        item.append(element('h3', annotation.id || annotation.kind || 'Correspondence'));
        for (const side of ['subject', 'object']) {
          const list = element('ul', '');
          for (const [index, end] of (annotation[side] || []).entries()) {
            const row = element('li', [end.title || end.citation?.title, end.location?.declaration,
              end.uri, end.version, end.role].filter(Boolean).join(' · '));
            const target = hit.endpoints?.[side]?.[index];
            if (target?.source_url?.startsWith('https://')) {
              const link = element('a', 'Open source');
              link.href = target.source_url;
              row.append(' ', link);
            }
            const declaration = end.location?.declaration || end.location?.identity;
            if (declaration) {
              const reverse = element('button', 'Find passages for this declaration');
              reverse.type = 'button';
              reverse.onclick = () => {
                form.reset();
                form.elements.declaration.value = declaration;
                form.elements.repository.value = end.uri || '';
                form.elements.revision.value = target?.version || end.version || '';
                form.requestSubmit();
              };
              row.append(' ', reverse);
            }
            list.append(row);
          }
          if (list.children.length) item.append(element('strong', side === 'subject' ? 'Source' : 'Target'), list);
          else if (side === 'object') item.append(element('p', 'No target linked by this provider.'));
        }
        const relation = annotation.relation === 'noMatch' ? 'Provider reports checked absence' : annotation.relation;
        item.append(element('p', [relation, annotation.status, annotation.note].filter(Boolean).join(' · ')));
        if (hit.verification === 'not_independently_verified') item.append(element('p', 'Independent verification unrecorded.'));
        const origin = element('a', hit.provider + ' · ' + hit.path + (hit.line ? '#' + hit.line : ''));
        origin.href = hit.origin + (hit.origin.includes('/blob/') && hit.line ? '#L' + hit.line : '');
        const details = element('details', '');
        details.append(element('summary', 'Full annotation and provenance'), element('pre', JSON.stringify(hit, null, 2)));
        item.append(origin, details);
        results.append(item);
      }
      next = page.next_offset;
      more.hidden = next === null;
      status.textContent = results.children.length ? results.children.length + ' correspondences shown' : 'No correspondence found.';
    } catch (error) {
      if (!controller.signal.aborted) status.textContent = error.message;
    }
  }
  form.addEventListener('submit', event => {
    event.preventDefault();
    params = new URLSearchParams([...new FormData(form)].filter(([, value]) => value.trim()));
    if (!params.size) { status.textContent = 'Enter a work, locator, or declaration.'; return; }
    next = 0;
    results.replaceChildren();
    load();
  });
  more.onclick = load;
})();
