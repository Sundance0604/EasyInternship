export async function api(path, options = {}) {
  const headers = {'X-Internship-Client': '1', ...options.headers};
  if (options.body && !(options.body instanceof FormData)) {
    headers['Content-Type'] = 'application/json';
    options = {...options, body: JSON.stringify(options.body)};
  }
  const response = await fetch('/api' + path, {...options, headers});
  if (!response.ok) {
    let error; try { error = await response.json(); } catch { error = {}; }
    throw new Error(typeof error.detail === 'string' ? error.detail : `请求失败 (${response.status})`);
  }
  return response.json();
}
export async function downloadDraft(id) {
  const response = await fetch(`/api/drafts/${id}/eml`, {headers:{'X-Internship-Client':'1'}});
  if (!response.ok) throw new Error('草稿导出失败');
  const url=URL.createObjectURL(await response.blob());
  const link=document.createElement('a'); link.href=url; link.download='application.eml'; link.click();
  setTimeout(()=>URL.revokeObjectURL(url), 1000);
}
export const splitTags = text => [...new Set(text.split(/[,，+\n;；]+/).map(x=>x.trim()).filter(Boolean))];
