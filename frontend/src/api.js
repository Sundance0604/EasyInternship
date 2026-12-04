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
export const splitTags = text => [...new Set(text.split(/[,，+\n;；]+/).map(x=>x.trim()).filter(Boolean))];

export async function downloadDiagnostics() {
  const response = await fetch('/api/diagnostics/export', {headers:{'X-Internship-Client':'1'}});
  if (!response.ok) throw new Error('诊断包导出失败，请尝试 EXE 的 --export-diagnostics 参数');
  const url=URL.createObjectURL(await response.blob());
  const link=document.createElement('a'); link.href=url; link.download='EasyInternship-diagnostics.zip';link.click();
  setTimeout(()=>URL.revokeObjectURL(url),1000);
}
