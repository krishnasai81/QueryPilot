import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Activity, AlertTriangle, ArrowDown, ArrowRight, Check, CheckCircle2, ChevronDown, ChevronRight, CircleHelp, Clock3, Code2, Database, History, Loader2, MessageSquare, Play, RefreshCw, Search, ShieldCheck, Sparkles, Table2, ThumbsDown, ThumbsUp, XCircle, Zap } from 'lucide-react';

const API = (import.meta.env.VITE_API_URL || 'http://localhost:8000').replace(/\/$/, '');
async function request(path, options = {}) {
  const response = await fetch(`${API}${path}`, { headers: { 'Content-Type': 'application/json', ...(options.headers || {}) }, ...options });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.detail || `Request failed (${response.status})`);
  return body;
}
const pretty = (value) => value == null ? '—' : typeof value === 'number' ? value.toLocaleString() : String(value);

export default function App() {
  const [health, setHealth] = useState(null);
  const [schema, setSchema] = useState([]);
  const [history, setHistory] = useState([]);
  const [question, setQuestion] = useState('');
  const [crossValidate, setCrossValidate] = useState(false);
  const [result, setResult] = useState(null);
  const [editedSql, setEditedSql] = useState('');
  const [execution, setExecution] = useState(null);
  const [busy, setBusy] = useState(false);
  const [executing, setExecuting] = useState(false);
  const [error, setError] = useState('');
  const [activeTab, setActiveTab] = useState('results');
  const [schemaOpen, setSchemaOpen] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(true);
  const [expandedTable, setExpandedTable] = useState('');
  const [feedback, setFeedback] = useState('');
  const [databaseUrl, setDatabaseUrl] = useState('');
  const [connectionStatus, setConnectionStatus] = useState('demo');
  const [selectedTables, setSelectedTables] = useState([]);
  const [connectionBusy, setConnectionBusy] = useState(false);

  const refresh = useCallback(async () => {
    try {
      const [h, s, hist] = await Promise.all([request('/health'), request('/v1/schema'), request('/v1/history?limit=20')]);
      setHealth(h); setSchema(s); setHistory(hist); setSelectedTables(s.map(t => t.name)); setError('');
    } catch (e) { setError(`Could not connect to the API: ${e.message}`); }
  }, []);
  useEffect(() => { refresh(); }, [refresh]);

  const connectDatabase = async () => {
    if (!databaseUrl.trim()) { setError('Enter a PostgreSQL or MySQL SQLAlchemy connection URL.'); return; }
    setConnectionBusy(true); setError(''); setConnectionStatus('connecting');
    try {
      const tested = await request('/v1/connections/test', { method: 'POST', body: JSON.stringify({ database_url: databaseUrl.trim() }) });
      const discovered = await request('/v1/connections/schema', { method: 'POST', body: JSON.stringify({ database_url: databaseUrl.trim() }) });
      setSchema(discovered); setSelectedTables(discovered.map(t => t.name)); setConnectionStatus(tested.dialect); setSchemaOpen(true); setResult(null);
    } catch (err) { setConnectionStatus('error'); setError(err.message); } finally { setConnectionBusy(false); }
  };
  const toggleTable = (name) => setSelectedTables(current => current.includes(name) ? current.filter(x => x !== name) : [...current, name]);

  const runQuery = async (e) => {
    e?.preventDefault(); if (!question.trim()) return;
    setBusy(true); setError(''); setExecution(null); setFeedback('');
    try {
      const data = await request('/v1/query', { method: 'POST', body: JSON.stringify({ question: question.trim(), database_url: databaseUrl.trim() || null, selected_tables: selectedTables, run_multi_query_validation: crossValidate }) });
      setResult(data); setEditedSql(data.sql || ''); setActiveTab('results');
      const hist = await request('/v1/history?limit=20'); setHistory(hist);
    } catch (err) { setError(err.message); } finally { setBusy(false); }
  };
  const runEdited = async () => {
    setExecuting(true); setError('');
    try { setExecution(await request('/v1/execute', { method: 'POST', body: JSON.stringify({ sql: editedSql, database_url: databaseUrl.trim() || null }) })); }
    catch (err) { setError(err.message); } finally { setExecuting(false); }
  };
  const sendFeedback = async (isCorrect) => {
    if (result?.query_id == null) return;
    try { await request('/v1/feedback', { method: 'POST', body: JSON.stringify({ query_id: result.query_id, is_correct: isCorrect }) }); setFeedback(isCorrect ? 'correct' : 'incorrect'); setHistory(await request('/v1/history?limit=20')); }
    catch (err) { setError(err.message); }
  };
  const shownResults = execution?.success ? execution.results : result?.results;
  const columns = useMemo(() => shownResults?.length ? Object.keys(shownResults[0]) : [], [shownResults]);
  const confidence = Math.max(0, Math.min(1, result?.confidence || 0));

  return <div className="app-shell">
    <aside className="sidebar">
      <div className="brand"><div className="brand-mark"><Database size={19}/></div><div><b>QueryPilot</b><span>TEXT TO SQL STUDIO</span></div></div>
      <div className="side-status"><span className={`status-dot ${health ? 'online' : ''}`}/><span>{health ? 'API connected' : 'Connecting to API'}</span><button onClick={refresh} title="Refresh"><RefreshCw size={14}/></button></div>
      <button className={`nav-item ${!historyOpen ? 'active' : ''}`} onClick={() => setHistoryOpen(false)}><MessageSquare size={17}/> Query workspace</button>
      <div className="history-heading"><span>RECENT QUERIES</span><button onClick={refresh} title="Refresh history"><RefreshCw size={13}/></button></div>
      <div className="history-list">
        {history.length === 0 && <p className="muted small">Your recent queries will appear here.</p>}
        {history.map(item => <button className="history-item" key={item.id} onClick={() => { setQuestion(item.question); setHistoryOpen(true); }}><span className="history-icon">{item.feedback === 'correct' ? <CheckCircle2 size={14}/> : item.feedback === 'incorrect' ? <XCircle size={14}/> : <Clock3 size={14}/>}</span><span className="history-copy"><b>{item.question}</b><small>{item.status} · {item.row_count ?? 0} rows</small></span></button>)}
      </div>
      <div className="sidebar-bottom"><div className="safe-card"><ShieldCheck size={17}/><div><b>Safety first</b><p>Read-only execution with SQL guardrails.</p></div></div><span className="version">QUERY PILOT · V1.0</span></div>
    </aside>

    <main className="main-content">
      <header className="topbar"><div className="breadcrumb">Workspace <ChevronRight size={14}/> <b>Query Studio</b></div><div className="topbar-right"><span className="backend-pill"><span className="status-dot online"/>{health?.llm_backend || 'LLM status'}</span><button className="icon-button" onClick={() => setSchemaOpen(!schemaOpen)} title="Database schema"><Database size={17}/></button></div></header>
      <div className="content-wrap">
        <div className="page-intro"><div><div className="eyebrow"><Sparkles size={14}/> NATURAL LANGUAGE QUERYING</div><h1>Ask your data anything.</h1><p>Turn plain English into reliable SQL. Every query is validated, sandboxed, and checked before results are returned.</p></div><div className="intro-icon"><Code2 size={30}/></div></div>
        {error && <div className="error-banner"><AlertTriangle size={17}/><span>{error}</span><button onClick={() => setError('')}><XCircle size={16}/></button></div>}
        <section className="ask-card connection-card">
          <div className="card-label"><span className="label-icon"><Database size={15}/></span><b>DATA SOURCE</b><span className="muted">· Connect your own database</span></div>
          <p className="muted small">Currently using: <b>{connectionStatus === 'demo' ? 'Built-in DuckDB demo' : connectionStatus === 'error' ? 'Connection failed' : connectionStatus === 'connecting' ? 'Connecting…' : connectionStatus}</b></p>
          <label className="connection-label">PostgreSQL or MySQL connection URL</label>
          <input className="connection-input" type="password" autoComplete="off" value={databaseUrl} onChange={e => setDatabaseUrl(e.target.value)} placeholder="postgresql://user:password@host:5432/database" />
          <div className="connection-actions"><span className="muted small">Credentials stay in this browser session and are sent to the backend over HTTPS; they are not saved by QueryPilot.</span><div className="connection-button-group"><button className="secondary-button" type="button" onClick={() => { setDatabaseUrl(''); setConnectionStatus('demo'); setResult(null); refresh(); }}>Use demo database</button><button className="primary-button" type="button" onClick={connectDatabase} disabled={connectionBusy || !databaseUrl.trim()}>{connectionBusy ? <><Loader2 className="spin" size={15}/> Connecting…</> : <><Database size={15}/> Test & load schema</>}</button></div></div>
          {schema.length > 0 && <div className="table-picker"><b>Available tables ({schema.length})</b><div className="table-picker-grid">{schema.map(t => <label key={t.name}><input type="checkbox" checked={selectedTables.includes(t.name)} onChange={() => toggleTable(t.name)}/><span>{t.name}</span><small>{t.columns.length} cols</small></label>)}</div><small className="muted">Select the tables the AI is allowed to use. If none are selected, no tables will be sent to the model.</small></div>}
        </section>
        <section className="ask-card"><div className="card-label"><span className="label-icon"><MessageSquare size={15}/></span><b>NEW QUERY</b><span className="muted">· Ask in natural language</span></div><form onSubmit={runQuery}><textarea value={question} onChange={e => setQuestion(e.target.value)} placeholder="e.g. Show me the top 5 products by total revenue this year..." rows={3}/><div className="ask-footer"><label className="toggle-label"><input type="checkbox" checked={crossValidate} onChange={e => setCrossValidate(e.target.checked)}/><span className="toggle-ui"/><span>Cross-validation <CircleHelp size={13}/></span><small>More thorough · slower</small></label><button className="primary-button" disabled={busy || !question.trim()}>{busy ? <><Loader2 className="spin" size={16}/> Generating...</> : <><Sparkles size={16}/> Generate SQL <ArrowRight size={16}/></>}</button></div></form></section>
        <div className="suggestions"><span>TRY ASKING</span>{['Top 5 products by units sold','Monthly revenue trend','Customers with the most orders'].map(q => <button key={q} onClick={() => setQuestion(q)}>{q}<ArrowRight size={12}/></button>)}</div>

        {busy && <div className="loading-card"><div className="loader-orbit"><Loader2 size={24}/></div><div><b>Analyzing your question</b><p>Generating SQL, applying guardrails, and validating the result...</p></div></div>}
        {result && !busy && <section className="results-section">
          <div className="section-heading"><div><div className="eyebrow">QUERY OUTPUT</div><h2>Execution report</h2></div><span className={`result-status ${result.status === 'ok' ? 'good' : result.status === 'blocked' ? 'bad' : 'warn'}`}>{result.status.replaceAll('_', ' ')}</span></div>
          {result.status === 'clarification_needed' && <div className="notice warning"><CircleHelp size={18}/><div><b>We need a little more context</b><p>This question has multiple possible interpretations. Choose a more specific question and try again.</p>{result.clarification?.interpretations?.map((x,i) => <div className="interpretation" key={i}><b>{x.label}</b><p>{x.explanation}</p><code>{x.example_sql}</code></div>)}</div></div>}
          {(result.status === 'blocked' || result.status === 'error') && <div className="notice danger"><AlertTriangle size={18}/><div><b>{result.status === 'blocked' ? 'Query blocked by safety guardrails' : 'Query could not be completed'}</b>{result.errors?.map((x,i) => <p key={i}>{x}</p>)}</div></div>}
          {result.sql && <>
            <div className="metric-grid"><div className="metric"><span>CONFIDENCE SCORE</span><b>{Math.round(confidence*100)}<small>%</small></b><div className="progress"><i style={{width:`${confidence*100}%`}}/></div></div><div className="metric"><span>ROWS RETURNED</span><b>{pretty(result.row_count)}</b></div><div className="metric"><span>EXECUTION TIME</span><b>{result.execution_time_ms == null ? '—' : `${Number(result.execution_time_ms).toFixed(1)}ms`}</b></div><div className="metric"><span>QUERY ID</span><b>#{result.query_id ?? '—'}</b></div></div>
            <div className="output-card"><div className="tabs"><button className={activeTab==='results'?'selected':''} onClick={() => setActiveTab('results')}><Table2 size={15}/> Results</button><button className={activeTab==='sql'?'selected':''} onClick={() => setActiveTab('sql')}><Code2 size={15}/> SQL editor</button><button className={activeTab==='checks'?'selected':''} onClick={() => setActiveTab('checks')}><ShieldCheck size={15}/> Validation</button></div>
              {activeTab === 'results' && <div className="table-wrap">{(execution?.success ? execution.results : result.results)?.length ? <table><thead><tr>{columns.map(c=><th key={c}>{c}</th>)}</tr></thead><tbody>{(execution?.success ? execution.results : result.results).map((row,i)=><tr key={i}>{columns.map(c=><td key={c}>{pretty(row[c])}</td>)}</tr>)}</tbody></table> : <div className="empty-results"><Table2 size={25}/><b>No rows to display</b><span>The query completed without returning records.</span></div>}</div>}
              {activeTab === 'sql' && <div className="sql-panel"><div className="sql-toolbar"><span><span className="language-dot"/> SQL · READ ONLY</span><button onClick={() => navigator.clipboard?.writeText(editedSql)}>Copy SQL</button></div><textarea className="sql-editor" value={editedSql} onChange={e=>setEditedSql(e.target.value)} spellCheck="false"/><div className="sql-actions"><span className="muted small">Edited queries pass through the same safety checks.</span><button className="primary-button" onClick={runEdited} disabled={executing || !editedSql.trim()}>{executing?<Loader2 className="spin" size={15}/>:<Play size={15}/>} Run edited SQL</button></div>{execution && <div className={`execution-message ${execution.success?'success':'failure'}`}>{execution.success ? `Executed successfully · ${execution.row_count} rows · ${Number(execution.execution_time_ms).toFixed(1)} ms` : execution.errors?.join(' · ')}</div>}</div>}
              {activeTab === 'checks' && <div className="checks-panel"><div className="check-row"><ShieldCheck size={18}/><div><b>SQL safety guardrails</b><span>Query passed through the backend safety pipeline.</span></div><Check size={17}/></div><div className="check-row"><Activity size={18}/><div><b>Confidence assessment</b><span>{Math.round(confidence*100)}% confidence score</span></div><span className="check-score">{Math.round(confidence*100)}%</span></div>{result.confidence_breakdown?.signals?.map((s,i)=><div className="signal-row" key={i}><b>{s.name}</b><span>{Number(s.score).toFixed(2)} · weight {s.weight}</span><small>{s.detail}</small></div>)}{result.hallucination_flags?.length > 0 && <div className="flag-list"><b><AlertTriangle size={15}/> Hallucination warnings</b>{result.hallucination_flags.map((f,i)=><p key={i}>{f}</p>)}</div>}{result.warnings?.map((w,i)=><p className="warning-text" key={i}>{w}</p>)}</div>}
            </div>
            <div className="feedback-row"><span>Was this result helpful?</span><button className={feedback==='correct'?'chosen':''} onClick={()=>sendFeedback(true)} disabled={feedback!==''}><ThumbsUp size={15}/> Yes, correct</button><button className={feedback==='incorrect'?'chosen':''} onClick={()=>sendFeedback(false)} disabled={feedback!==''}><ThumbsDown size={15}/> Needs improvement</button>{feedback && <small>Thanks for your feedback.</small>}</div>
          </>}
        </section>}

        <section className={`schema-card ${schemaOpen?'expanded':''}`}><button className="schema-header" onClick={()=>setSchemaOpen(!schemaOpen)}><div className="schema-title"><div className="schema-icon"><Database size={17}/></div><div><b>Database schema</b><span>{schema.length} tables detected · inspect available data</span></div></div><ChevronDown size={18}/></button>{schemaOpen && <div className="schema-content">{schema.map(t=><div className="schema-table" key={t.name}><button onClick={()=>setExpandedTable(expandedTable===t.name?'':t.name)}><Table2 size={15}/><b>{t.name}</b><span>{t.columns.length} columns</span>{expandedTable===t.name?<ChevronDown size={15}/>:<ChevronRight size={15}/>}</button>{expandedTable===t.name && <div className="columns-list">{t.columns.map(c=><div className="column-row" key={c.name}><span>{c.name}</span><code>{c.type}</code><small>{c.is_primary_key?'PRIMARY KEY':c.foreign_key?`FK → ${c.foreign_key}`:''}</small></div>)}</div>}</div>)}</div>}</section>
        <footer>Built with Python · FastAPI · React <span>Read-only SQL execution <ShieldCheck size={13}/></span></footer>
      </div>
    </main>
  </div>;
}
