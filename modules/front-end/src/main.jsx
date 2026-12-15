import React, { useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import Markdown from 'react-markdown';
import { login, streamTurn } from './api.js';
import './style.css';

const prompts = [
  { title: 'Thời giờ làm việc', text: 'Điều 105 Khoản 2 Bộ luật Lao động 2019 quy định gì về thời giờ làm việc theo tuần? Hãy dẫn nguồn.' },
  { title: 'Nghỉ giữa ca đêm', text: 'Người lao động làm ca đêm được nghỉ giữa giờ như thế nào? Hãy dẫn nguồn trong kho luật.' },
  { title: 'Nghỉ hằng tuần', text: 'Nếu không thể nghỉ hằng tuần vì chu kỳ lao động, doanh nghiệp phải bố trí ngày nghỉ thế nào? Hãy dẫn nguồn.' },
];

function SignIn({ onLogin }) {
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  async function submit(event) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    setBusy(true);
    setError('');
    try {
      const username = fields.get('username');
      onLogin({ ...await login(username, fields.get('password')), username });
    } catch (issue) {
      setError(issue.message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="sign-in" aria-labelledby="sign-in-heading">
      <span className="mark large" aria-hidden="true">§</span>
      <h1 id="sign-in-heading">Đăng nhập</h1>
      <p>Tra cứu văn bản và kiểm tra căn cứ pháp lý.</p>
      <form onSubmit={submit}>
        <label htmlFor="username">Tên đăng nhập</label>
        <input id="username" name="username" autoComplete="username" required />
        <label htmlFor="password">Mật khẩu</label>
        <input id="password" name="password" type="password" autoComplete="current-password" required />
        {error && <p className="error" role="alert">{error}</p>}
        <button className="primary" disabled={busy}>{busy ? 'Đang đăng nhập…' : 'Đăng nhập'}</button>
      </form>
    </section>
  );
}

function App() {
  const [session, setSession] = useState(null);
  const [items, setItems] = useState([]);
  const [thread, setThread] = useState(null);
  const [draft, setDraft] = useState('');
  const [busy, setBusy] = useState(false);
  const [live, setLive] = useState('');
  const [approval, setApproval] = useState(null);
  const [error, setError] = useState('');
  const tail = useRef(null);
  const composer = useRef(null);

  useEffect(() => {
    if (items.length || busy || approval) tail.current?.scrollIntoView({ block: 'nearest' });
  }, [items.length, busy, live, approval]);

  function clear() {
    setItems([]);
    setThread(null);
    setDraft('');
    setApproval(null);
    setError('');
  }

  async function send(text, decision) {
    const isDecision = typeof decision === 'boolean';
    const question = text.trim();
    if (busy || (!isDecision && (!question || approval)) || (isDecision && (!thread || !approval))) return;
    setBusy(true);
    setError('');
    setLive('');
    if (!isDecision) {
      setItems(previous => [...previous, { role: 'user', text: question }]);
      setDraft('');
    }
    try {
      await streamTurn(
        isDecision ? '/api/chat/resume' : '/api/chat',
        isDecision ? { thread_id: thread, approve: decision } : { thread_id: thread, message: question },
        session.access_token,
        (event, data) => {
          if (event === 'start') setThread(data.thread_id);
          if (event === 'delta') setLive(previous => previous + data.text);
          if (event === 'reset') setLive('');
          if (event === 'done') {
            setLive('');
            setApproval(data.interrupt || null);
            if (data.answer) {
              setItems(previous => [...previous, { role: 'assistant', text: data.answer, tools: data.tool_calls }]);
            } else if (!data.interrupt) setError('Agent không trả về câu trả lời.');
          }
        },
      );
    } catch (issue) {
      setError(issue.message);
      setLive('');
      if (issue.status === 401) {
        clear();
        setSession(null);
        setError(issue.message);
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="app">
      <aside className="sidebar">
        <div className="identity">
          <span className="mark" aria-hidden="true">§</span>
          <div><strong>Luật Việt</strong><small>Trợ lý pháp luật</small></div>
        </div>
        {session && <>
          <button className="new-chat" disabled={busy} onClick={() => { clear(); composer.current?.focus(); }}>
            <span aria-hidden="true">＋</span> Cuộc trò chuyện mới
          </button>
          <nav aria-label="Câu hỏi gợi ý">
            <h2>Chủ đề tra cứu</h2>
            {prompts.map(prompt => (
              <button key={prompt.title} disabled={busy || Boolean(approval)}
                onClick={() => { setDraft(prompt.text); composer.current?.focus(); }}>{prompt.title}</button>
            ))}
          </nav>
          <div className="account">
            <span className="avatar" aria-hidden="true">{session.username.slice(0, 1).toUpperCase()}</span>
            <div><strong>{session.username}</strong><small>{session.role === 'viewer' ? 'Người xem' : 'Phân tích viên'}</small></div>
            <button disabled={busy} onClick={() => { clear(); setSession(null); }}>Đăng xuất</button>
          </div>
        </>}
      </aside>
      <main>
        <header className="topbar"><span>Tra cứu pháp luật</span>{session && <span className="scope">Kho văn bản</span>}</header>
        {!session ? <div className="login-page">
          {error && <p role="alert" className="error">{error}</p>}
          <SignIn onLogin={credentials => { setError(''); setSession(credentials); }} />
        </div> : <>
          <div className="conversation">
            {!items.length ? <section className="welcome">
              <span className="mark large" aria-hidden="true">§</span>
              <h1>Bạn muốn tra cứu<br />quy định nào?</h1>
              <p>Đặt câu hỏi bằng tiếng Việt và xem căn cứ từ kho văn bản.</p>
              <div className="prompt-list">
                {prompts.map(prompt => <button key={prompt.title} onClick={() => send(prompt.text)}>
                  <span>{prompt.title}</span><span aria-hidden="true">↗</span>
                </button>)}
              </div>
            </section> : <section className="messages" aria-label="Cuộc trò chuyện">
              {items.map((item, index) => <article className={`message ${item.role}`} key={index}>
                <span className="speaker">{item.role === 'user' ? 'Bạn' : 'Luật Việt'}</span>
                {item.role === 'user' ? <p>{item.text}</p> : <Markdown>{item.text}</Markdown>}
                {!!item.tools?.length && <details><summary>Công cụ đã dùng</summary>{[...new Set(item.tools)].join(', ')}</details>}
              </article>)}
              {busy && <article className="message assistant" aria-busy="true">
                <span className="speaker">Luật Việt</span>
                {live ? <Markdown>{live}</Markdown> : <p role="status" className="pending">Đang tra cứu…</p>}
              </article>}
            </section>}
            {approval && <section className="approval" aria-label="Yêu cầu phê duyệt">
              <strong>Cần phê duyệt</strong>
              <p>{approval.message}</p>
              {approval.reason && <p>Lý do: {approval.reason}</p>}
              <button className="primary" disabled={busy} onClick={() => send('', true)}>Phê duyệt</button>
              <button className="secondary" disabled={busy} onClick={() => send('', false)}>Từ chối</button>
            </section>}
            <div ref={tail} />
          </div>
          <form className="composer" onSubmit={event => { event.preventDefault(); void send(draft); }}>
            {error && <p className="error" role="alert">{error}</p>}
            <div className="input-row">
              <textarea aria-label="Câu hỏi" placeholder="Nhập câu hỏi của bạn…" rows="2" ref={composer}
                value={draft} maxLength={4000} onChange={event => setDraft(event.target.value)}
                disabled={busy || Boolean(approval)} onKeyDown={event => {
                  if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
                    event.preventDefault();
                    void send(draft);
                  }
                }} />
              <button className="primary send" disabled={busy || !draft.trim() || Boolean(approval)} aria-label="Gửi câu hỏi">Gửi <span aria-hidden="true">↑</span></button>
            </div>
          </form>
        </>}
      </main>
    </div>
  );
}

createRoot(document.getElementById('root')).render(<App />);
