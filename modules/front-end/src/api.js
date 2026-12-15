export async function login(username, password) {
  const response = await fetch('/api/login', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username, password }),
  });
  if (!response.ok) {
    throw new Error(response.status === 401 ? 'Tên đăng nhập hoặc mật khẩu chưa đúng.' : 'Không kết nối được với Agent.');
  }
  return response.json();
}

export async function streamTurn(path, body, token, onEvent) {
  const response = await fetch(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}`, Accept: 'text/event-stream' },
    body: JSON.stringify(body),
  });
  if (!response.ok || !response.body || !response.headers.get('content-type')?.includes('text/event-stream')) {
    const message = {
      401: 'Phiên đã hết hạn. Hãy đăng nhập lại.',
      403: 'Tài khoản này không có quyền thực hiện thao tác.',
    }[response.status];
    throw Object.assign(new Error(message || 'Không thể mở luồng trả lời.'), { status: response.status });
  }

  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let pending = '';
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      pending += value;
      let separator;
      while ((separator = /\r?\n\r?\n/.exec(pending))) {
        const frame = pending.slice(0, separator.index);
        pending = pending.slice(separator.index + separator[0].length);
        const lines = frame.split(/\r?\n/);
        const event = lines.find(line => line.startsWith('event:'))?.slice(6).trim();
        const data = lines.filter(line => line.startsWith('data:')).map(line => line.slice(5).trimStart()).join('\n');
        if (!event || !data) continue;
        const payload = JSON.parse(data);
        if (event === 'error') throw new Error(payload.message);
        onEvent(event, payload);
        if (event === 'done') return;
      }
    }
    throw new Error('Kết nối bị gián đoạn trước khi Agent hoàn tất.');
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}
