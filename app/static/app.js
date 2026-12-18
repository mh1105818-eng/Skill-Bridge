// Small shared helpers. Pages add their own behaviour in a scripts block.
async function postJSON(url, body) {
  try {
    const r = await fetch(url, {
      method: 'POST',
      headers: {'Content-Type': 'application/json', 'Accept': 'application/json'},
      body: JSON.stringify(body),
    });
    const data = await r.json().catch(() => ({}));
    if (!r.ok && !data.error) data.error = 'Something went wrong (' + r.status + ').';
    return data;
  } catch (e) {
    return {error: 'Could not reach the app. Is it still running?'};
  }
}
