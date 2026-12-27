import React, { useEffect, useState } from 'react'
import {
  Activity,
  Bot,
  CheckCircle2,
  Cpu,
  FlaskConical,
  KeyRound,
  RefreshCw,
  ShieldAlert,
  Sparkles,
  Terminal,
  Zap,
} from 'lucide-react'

const API_BASE = import.meta.env.VITE_API_BASE_URL || ''

async function api(path, opts = {}) {
  const res = await fetch(`${API_BASE}${path}`, {
    headers: { 'Content-Type': 'application/json', ...(opts.headers || {}) },
    ...opts,
  })
  const data = await res.json().catch(() => ({}))
  if (!res.ok) throw new Error(data?.detail || data?.error?.message || `HTTP ${res.status}`)
  return data
}

const TABS = [
  { id: 'observability', label: 'Observability & Traces', icon: Activity },
  { id: 'teams', label: 'Teams, Keys & Policies', icon: KeyRound },
  { id: 'prompts', label: 'Prompts & Evals', icon: FlaskConical },
  { id: 'agent', label: 'Refund Agent', icon: Bot },
  { id: 'playground', label: 'Gateway & MCP', icon: Terminal },
]

export default function App() {
  const [tab, setTab] = useState('observability')
  const [summary, setSummary] = useState(null)
  const [traces, setTraces] = useState([])
  const [teams, setTeams] = useState([])
  const [prompts, setPrompts] = useState([])
  const [evalRuns, setEvalRuns] = useState([])
  const [orders, setOrders] = useState([])
  const [loading, setLoading] = useState(false)
  const [banner, setBanner] = useState('')

  const refreshAll = async () => {
    setLoading(true)
    try {
      const [s, tr, tm, pr, er, ord] = await Promise.all([
        api('/api/observability/summary'),
        api('/api/observability/traces?limit=30'),
        api('/api/teams'),
        api('/api/prompts'),
        api('/api/evals/runs'),
        api('/api/agent/orders'),
      ])
      setSummary(s)
      setTraces(tr.traces || [])
      setTeams(tm.teams || [])
      setPrompts(pr.prompts || [])
      setEvalRuns(er.runs || [])
      setOrders(ord.orders || [])
    } catch (e) {
      setBanner(`Error loading data: ${e.message}`)
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    refreshAll()
  }, [])

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100">
      <header className="border-b border-slate-800 bg-slate-900/80 backdrop-blur sticky top-0 z-20">
        <div className="max-w-7xl mx-auto px-4 py-3 flex items-center justify-between gap-4">
          <div className="flex items-center gap-3">
            <div className="w-9 h-9 rounded-lg bg-rose-600 flex items-center justify-center font-bold text-white shadow">
              T
            </div>
            <div>
              <h1 className="text-lg font-semibold tracking-tight">Tomato AI Platform</h1>
              <p className="text-xs text-slate-400">OpenAI-Compatible LLM Gateway · Control Plane · Observability</p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <button
              onClick={refreshAll}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs font-medium border border-slate-700 cursor-pointer"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
              Refresh
            </button>
          </div>
        </div>

        <nav className="max-w-7xl mx-auto px-4 flex gap-1 overflow-x-auto">
          {TABS.map((t) => {
            const Icon = t.icon
            const active = tab === t.id
            return (
              <button
                key={t.id}
                onClick={() => setTab(t.id)}
                className={`flex items-center gap-2 px-4 py-2.5 text-sm font-medium border-b-2 transition cursor-pointer whitespace-nowrap ${
                  active
                    ? 'border-rose-500 text-rose-400'
                    : 'border-transparent text-slate-400 hover:text-slate-200'
                }`}
              >
                <Icon className="w-4 h-4" />
                {t.label}
              </button>
            )
          })}
        </nav>
      </header>

      {banner && (
        <div className="max-w-7xl mx-auto px-4 mt-4">
          <div className="bg-amber-950/60 border border-amber-700 text-amber-200 px-4 py-2 rounded-lg text-sm flex justify-between items-center">
            <span>{banner}</span>
            <button onClick={() => setBanner('')} className="text-xs underline cursor-pointer">dismiss</button>
          </div>
        </div>
      )}

      <main className="max-w-7xl mx-auto px-4 py-6 space-y-6">
        {tab === 'observability' && <ObservabilityTab summary={summary} traces={traces} />}
        {tab === 'teams' && <TeamsTab teams={teams} onRefresh={refreshAll} setBanner={setBanner} />}
        {tab === 'prompts' && <PromptsTab prompts={prompts} evalRuns={evalRuns} onRefresh={refreshAll} setBanner={setBanner} />}
        {tab === 'agent' && <RefundAgentTab orders={orders} onRefresh={refreshAll} setBanner={setBanner} />}
        {tab === 'playground' && <PlaygroundTab onRefresh={refreshAll} setBanner={setBanner} />}
      </main>
    </div>
  )
}

function MetricCard({ label, value, sub }) {
  return (
    <div className="bg-slate-900 border border-slate-800 rounded-xl p-4">
      <div className="text-xs text-slate-400 uppercase tracking-wider">{label}</div>
      <div className="text-2xl font-bold mt-1 text-slate-100">{value}</div>
      {sub && <div className="text-xs text-slate-400 mt-1">{sub}</div>}
    </div>
  )
}

function ObservabilityTab({ summary, traces }) {
  if (!summary) return <div className="text-slate-400 text-sm">Loading observability metrics...</div>
  return (
    <div className="space-y-6">
      <div className="grid grid-cols-2 md:grid-cols-5 gap-4">
        <MetricCard label="Total Requests" value={summary.total_requests} sub={`${summary.fallback_count} fallbacks`} />
        <MetricCard label="p50 Latency" value={`${summary.p50_latency_ms} ms`} sub="End-to-end" />
        <MetricCard label="p95 Latency" value={`${summary.p95_latency_ms} ms`} sub="End-to-end" />
        <MetricCard label="Cache Hit Rate" value={`${summary.cache_hit_rate}%`} sub="Semantic cache" />
        <MetricCard label="Error Rate" value={`${summary.error_rate}%`} sub="4xx + 5xx" />
      </div>

      <div className="grid md:grid-cols-2 gap-6">
        <div className="bg-slate-900 border border-slate-800 rounded-xl p-4">
          <h2 className="text-sm font-semibold mb-3 flex items-center gap-2">
            <Cpu className="w-4 h-4 text-rose-400" /> Provider Circuit Breakers
          </h2>
          <div className="space-y-2">
            {(summary.provider_health || []).map((p) => (
              <div key={p.provider} className="flex items-center justify-between bg-slate-950/60 px-3 py-2 rounded-lg border border-slate-800">
                <div>
                  <span className="font-medium capitalize">{p.provider}</span>
                  <span className="text-xs text-slate-400 ml-2">
                    {p.total_successes} ok · {p.total_failures} fail
                  </span>
                </div>
                <span
                  className={`text-xs px-2 py-0.5 rounded font-semibold ${
                    p.state === 'CLOSED'
                      ? 'bg-emerald-950 text-emerald-300 border border-emerald-800'
                      : p.state === 'HALF_OPEN'
                      ? 'bg-amber-950 text-amber-300 border border-amber-800'
                      : 'bg-rose-950 text-rose-300 border border-rose-800'
                  }`}
                >
                  {p.state}
                </span>
              </div>
            ))}
          </div>
        </div>

        <div className="bg-slate-900 border border-slate-800 rounded-xl p-4">
          <h2 className="text-sm font-semibold mb-3">Spend by Team (₹)</h2>
          <div className="space-y-2">
            {(summary.spend_by_team || []).map((t) => {
              const pct = Math.min(100, (t.spent_inr / Math.max(1, t.budget_inr)) * 100)
              return (
                <div key={t.team_id} className="bg-slate-950/60 p-3 rounded-lg border border-slate-800">
                  <div className="flex justify-between text-sm">
                    <span className="font-medium">{t.team_name} <span className="text-xs text-slate-400">({t.policy})</span></span>
                    <span className="font-mono text-xs">₹{t.spent_inr.toFixed(4)} / ₹{t.budget_inr}</span>
                  </div>
                  <div className="w-full h-1.5 bg-slate-800 rounded-full mt-2 overflow-hidden">
                    <div className="h-full bg-rose-500" style={{ width: `${pct}%` }} />
                  </div>
                </div>
              )
            })}
          </div>
        </div>
      </div>

      <div className="bg-slate-900 border border-slate-800 rounded-xl overflow-hidden">
        <div className="px-4 py-3 border-b border-slate-800 flex justify-between items-center">
          <h2 className="text-sm font-semibold">Recent Async Traces (PII Redacted)</h2>
          <span className="text-xs text-slate-400">Showing latest {traces.length}</span>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-xs text-left">
            <thead className="bg-slate-950 text-slate-400 uppercase">
              <tr>
                <th className="px-3 py-2">Team</th>
                <th className="px-3 py-2">Provider / Model</th>
                <th className="px-3 py-2">Status</th>
                <th className="px-3 py-2">Tokens</th>
                <th className="px-3 py-2">Cost (₹)</th>
                <th className="px-3 py-2">Latency</th>
                <th className="px-3 py-2">Flags</th>
                <th className="px-3 py-2">Redacted Prompt</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800">
              {traces.map((tr) => (
                <tr key={tr.id} className="hover:bg-slate-800/40">
                  <td className="px-3 py-2 font-medium">{tr.team_name || tr.team_id.slice(0, 8)}</td>
                  <td className="px-3 py-2 font-mono">{tr.provider} / {tr.resolved_model || tr.requested_model}</td>
                  <td className="px-3 py-2">
                    <span className={`px-1.5 py-0.5 rounded ${tr.status_code < 400 ? 'bg-emerald-950 text-emerald-300' : 'bg-rose-950 text-rose-300'}`}>
                      {tr.status_code}
                    </span>
                  </td>
                  <td className="px-3 py-2 font-mono">{tr.total_tokens}</td>
                  <td className="px-3 py-2 font-mono">₹{tr.cost_inr.toFixed(4)}</td>
                  <td className="px-3 py-2 font-mono">{tr.latency_ms} ms</td>
                  <td className="px-3 py-2 space-x-1">
                    {tr.cache_hit && <span className="px-1.5 py-0.5 rounded bg-sky-950 text-sky-300">CACHE</span>}
                    {tr.fallback_used && <span className="px-1.5 py-0.5 rounded bg-amber-950 text-amber-300">FALLBACK</span>}
                    {tr.guardrail_action !== 'none' && (
                      <span className="px-1.5 py-0.5 rounded bg-purple-950 text-purple-300">{tr.guardrail_action}</span>
                    )}
                  </td>
                  <td className="px-3 py-2 text-slate-400 max-w-xs truncate">{tr.redacted_prompt_preview}</td>
                </tr>
              ))}
              {traces.length === 0 && (
                <tr><td colSpan="8" className="px-4 py-6 text-center text-slate-500">No traces yet. Run a request in Refund Agent or Gateway Playground!</td></tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  )
}

function TeamsTab({ teams, onRefresh, setBanner }) {
  const [name, setName] = useState('')
  const [policy, setPolicy] = useState('cheapest')
  const [budget, setBudget] = useState(500)
  const [topics, setTopics] = useState('')
  const [createdKey, setCreatedKey] = useState('')

  const handleCreate = async (e) => {
    e.preventDefault()
    if (!name.trim()) return
    try {
      const res = await api('/api/teams', {
        method: 'POST',
        body: JSON.stringify({
          name,
          routing_policy: policy,
          budget_inr: Number(budget),
          blocked_topics: topics.split(',').map((s) => s.trim()).filter(Boolean),
        }),
      })
      setCreatedKey(res.api_key)
      setName('')
      setTopics('')
      onRefresh()
    } catch (err) {
      setBanner(err.message)
    }
  }

  const updatePolicy = async (teamId, newPolicy) => {
    try {
      await api(`/api/teams/${teamId}`, {
        method: 'PATCH',
        body: JSON.stringify({ routing_policy: newPolicy }),
      })
      onRefresh()
    } catch (err) {
      setBanner(err.message)
    }
  }

  return (
    <div className="space-y-6">
      <form onSubmit={handleCreate} className="bg-slate-900 border border-slate-800 rounded-xl p-4 grid md:grid-cols-5 gap-3 items-end">
        <div>
          <label className="text-xs text-slate-400">Team Name</label>
          <input value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Logistics AI" className="w-full mt-1 px-3 py-2 bg-slate-950 border border-slate-800 rounded-lg text-sm" />
        </div>
        <div>
          <label className="text-xs text-slate-400">Routing Policy</label>
          <select value={policy} onChange={(e) => setPolicy(e.target.value)} className="w-full mt-1 px-3 py-2 bg-slate-950 border border-slate-800 rounded-lg text-sm">
            <option value="cheapest">cheapest</option>
            <option value="fastest">fastest</option>
            <option value="best_quality">best_quality</option>
            <option value="ab_test">ab_test</option>
          </select>
        </div>
        <div>
          <label className="text-xs text-slate-400">Budget (₹)</label>
          <input type="number" value={budget} onChange={(e) => setBudget(e.target.value)} className="w-full mt-1 px-3 py-2 bg-slate-950 border border-slate-800 rounded-lg text-sm" />
        </div>
        <div>
          <label className="text-xs text-slate-400">Blocked Topics (comma-sep)</label>
          <input value={topics} onChange={(e) => setTopics(e.target.value)} placeholder="politics, crypto" className="w-full mt-1 px-3 py-2 bg-slate-950 border border-slate-800 rounded-lg text-sm" />
        </div>
        <button type="submit" className="px-4 py-2 bg-rose-600 hover:bg-rose-500 rounded-lg text-sm font-semibold cursor-pointer">
          Create Team & Key
        </button>
      </form>

      {createdKey && (
        <div className="bg-emerald-950/50 border border-emerald-700 p-3 rounded-lg text-sm flex items-center justify-between">
          <span>New API Key (copy now): <code className="font-mono text-emerald-300 select-all">{createdKey}</code></span>
          <button onClick={() => setCreatedKey('')} className="text-xs underline cursor-pointer">close</button>
        </div>
      )}

      <div className="grid md:grid-cols-2 gap-4">
        {teams.map((tm) => (
          <div key={tm.id} className="bg-slate-900 border border-slate-800 rounded-xl p-4 space-y-3">
            <div className="flex justify-between items-start">
              <div>
                <h3 className="font-semibold text-base">{tm.name}</h3>
                <p className="text-xs text-slate-400">Spent ₹{tm.spent_inr} / ₹{tm.budget_inr} · {tm.tokens_used} tokens</p>
              </div>
              <select
                value={tm.routing_policy}
                onChange={(e) => updatePolicy(tm.id, e.target.value)}
                className="px-2 py-1 bg-slate-950 border border-slate-700 rounded text-xs"
              >
                <option value="cheapest">cheapest</option>
                <option value="fastest">fastest</option>
                <option value="best_quality">best_quality</option>
                <option value="ab_test">ab_test</option>
              </select>
            </div>
            <div className="flex flex-wrap gap-1.5 text-xs">
              <span className="px-2 py-0.5 rounded bg-slate-800">PII Redaction: {tm.pii_redaction_enabled ? 'ON' : 'OFF'}</span>
              <span className="px-2 py-0.5 rounded bg-slate-800">Cache ≥ {tm.cache_similarity_threshold}</span>
              {(tm.blocked_topics || []).map((bt) => (
                <span key={bt} className="px-2 py-0.5 rounded bg-rose-950 text-rose-300">blocked: {bt}</span>
              ))}
            </div>
            <div className="border-t border-slate-800 pt-2 space-y-1">
              {tm.keys.map((k) => (
                <div key={k.id} className="flex justify-between text-xs text-slate-400 font-mono">
                  <span>{k.key_prefix}••• ({k.label})</span>
                  <span>{k.rpm_limit} RPM · {k.is_active ? 'active' : 'revoked'}</span>
                </div>
              ))}
            </div>
          </div>
        ))}
      </div>
    </div>
  )
}

function PromptsTab({ prompts, evalRuns, onRefresh, setBanner }) {
  const [running, setRunning] = useState(false)

  useEffect(() => {
    const hasActive = evalRuns.some((r) => r.status === 'pending' || r.status === 'running')
    if (!hasActive) return
    const timer = setInterval(onRefresh, 2000)
    return () => clearInterval(timer)
  }, [evalRuns, onRefresh])

  const promote = async (name, version) => {
    try {
      await api(`/api/prompts/${name}/promote/${version}`, { method: 'POST' })
      onRefresh()
    } catch (err) {
      setBanner(err.message)
    }
  }

  const runEval = async () => {
    setRunning(true)
    try {
      await api('/api/evals/runs', {
        method: 'POST',
        body: JSON.stringify({
          dataset_name: 'tomato-refund-eval-v1',
          prompt_name: 'refund-decision',
          versions: [1, 2],
        }),
      })
      setTimeout(onRefresh, 1500)
    } catch (err) {
      setBanner(err.message)
    } finally {
      setRunning(false)
    }
  }

  return (
    <div className="space-y-6">
      <div className="flex justify-between items-center">
        <h2 className="text-base font-semibold">Prompt Registry (Zero-Deploy Promotion)</h2>
        <button
          onClick={runEval}
          disabled={running}
          className="inline-flex items-center gap-2 px-4 py-2 bg-rose-600 hover:bg-rose-500 rounded-lg text-sm font-semibold cursor-pointer disabled:opacity-50"
        >
          <Sparkles className="w-4 h-4" />
          {running ? 'Starting Eval...' : 'Run Eval: v1 vs v2 across 2 Models'}
        </button>
      </div>

      {prompts.map((p) => (
        <div key={p.id} className="bg-slate-900 border border-slate-800 rounded-xl p-4 space-y-3">
          <div className="flex justify-between items-center">
            <div>
              <h3 className="font-semibold">{p.name}</h3>
              <p className="text-xs text-slate-400">{p.description}</p>
            </div>
            <span className="text-xs px-2.5 py-1 rounded-full bg-emerald-950 text-emerald-300 border border-emerald-800">
              Live: v{p.active_version}
            </span>
          </div>
          <div className="grid md:grid-cols-2 gap-3">
            {p.versions.map((v) => (
              <div key={v.id} className="bg-slate-950/70 border border-slate-800 rounded-lg p-3 space-y-2">
                <div className="flex justify-between items-center">
                  <span className="font-mono text-xs font-semibold">Version {v.version}</span>
                  {p.active_version === v.version ? (
                    <span className="text-xs text-emerald-400 flex items-center gap-1"><CheckCircle2 className="w-3.5 h-3.5" /> Active</span>
                  ) : (
                    <button onClick={() => promote(p.name, v.version)} className="text-xs px-2 py-1 rounded bg-slate-800 hover:bg-slate-700 cursor-pointer">
                      Promote to Live
                    </button>
                  )}
                </div>
                <p className="text-xs text-slate-300">{v.system_prompt}</p>
                <p className="text-xs font-mono text-slate-500">{v.user_template}</p>
              </div>
            ))}
          </div>
        </div>
      ))}

      <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 space-y-3">
        <h3 className="text-sm font-semibold">Eval Comparison Runs</h3>
        {evalRuns.map((run) => (
          <div key={run.id} className="bg-slate-950/60 border border-slate-800 rounded-lg p-3 space-y-2">
            <div className="flex justify-between text-xs">
              <span className="font-mono">Run {run.id.slice(0, 8)} · status: <strong>{run.status}</strong></span>
              <span className="text-slate-400">{new Date(run.created_at).toLocaleString()}</span>
            </div>
            {run.results?.comparisons && (
              <table className="w-full text-xs text-left mt-2">
                <thead className="text-slate-400 border-b border-slate-800">
                  <tr>
                    <th className="py-1">Prompt</th>
                    <th className="py-1">Provider / Model</th>
                    <th className="py-1">Accuracy</th>
                    <th className="py-1">Avg Latency</th>
                    <th className="py-1">Total Cost</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60">
                  {run.results.comparisons.map((c, idx) => (
                    <tr key={idx}>
                      <td className="py-1.5 font-mono">{c.prompt}</td>
                      <td className="py-1.5 font-mono">{c.provider} / {c.model}</td>
                      <td className="py-1.5 font-semibold text-emerald-400">{c.accuracy}% ({c.passed}/{c.total})</td>
                      <td className="py-1.5 font-mono">{c.avg_latency_ms} ms</td>
                      <td className="py-1.5 font-mono">₹{c.total_cost_inr.toFixed(6)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        ))}
      </div>
    </div>
  )
}

function RefundAgentTab({ orders, onRefresh, setBanner }) {
  const [msg, setMsg] = useState('Please refund order ORD-1001, the left earbud is not charging. My phone is 9876543210.')
  const [result, setResult] = useState(null)
  const [running, setRunning] = useState(false)

  const runAgent = async (e) => {
    e.preventDefault()
    setRunning(true)
    try {
      const res = await api('/api/agent/refund', {
        method: 'POST',
        body: JSON.stringify({ message: msg }),
      })
      setResult(res)
      onRefresh()
    } catch (err) {
      setBanner(err.message)
    } finally {
      setRunning(false)
    }
  }

  return (
    <div className="grid md:grid-cols-2 gap-6">
      <div className="space-y-4">
        <form onSubmit={runAgent} className="bg-slate-900 border border-slate-800 rounded-xl p-4 space-y-3">
          <h2 className="text-sm font-semibold">Tomato Refund-Resolution Agent (Gateway-Only)</h2>
          <textarea
            rows={3}
            value={msg}
            onChange={(e) => setMsg(e.target.value)}
            className="w-full px-3 py-2 bg-slate-950 border border-slate-800 rounded-lg text-sm"
          />
          <button
            type="submit"
            disabled={running}
            className="px-4 py-2 bg-rose-600 hover:bg-rose-500 rounded-lg text-sm font-semibold cursor-pointer disabled:opacity-50"
          >
            {running ? 'Agent Running...' : 'Run Refund Agent'}
          </button>
        </form>

        {result && (
          <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 space-y-3">
            <div className="text-sm font-semibold text-emerald-400">Resolution</div>
            <p className="text-sm text-slate-200 whitespace-pre-wrap">{result.answer}</p>
            <div className="text-xs text-slate-400 font-semibold pt-2">Tool Calls ({result.tool_trace?.length || 0})</div>
            <div className="space-y-2">
              {(result.tool_trace || []).map((tc, i) => (
                <div key={i} className="bg-slate-950 p-2.5 rounded border border-slate-800 text-xs font-mono">
                  <div className="text-rose-400">{tc.tool}({JSON.stringify(tc.args)})</div>
                  <div className="text-slate-400 mt-1">{JSON.stringify(tc.result)}</div>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>

      <div className="bg-slate-900 border border-slate-800 rounded-xl p-4">
        <h2 className="text-sm font-semibold mb-3">Mock Orders Database</h2>
        <div className="space-y-2">
          {orders.map((o) => (
            <div key={o.order_id} className="bg-slate-950/60 border border-slate-800 rounded-lg p-3 text-xs flex justify-between items-center">
              <div>
                <div className="font-semibold text-slate-200">{o.order_id} · {o.item_name} (₹{o.amount_inr})</div>
                <div className="text-slate-400">{o.customer_name} · {o.days_since_delivery}d ago · {o.is_perishable ? 'Perishable' : 'Standard'}</div>
              </div>
              <span className={`px-2 py-0.5 rounded font-semibold ${o.status === 'refunded' ? 'bg-emerald-950 text-emerald-300' : 'bg-slate-800 text-slate-300'}`}>
                {o.status}
              </span>
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}

function PlaygroundTab({ onRefresh, setBanner }) {
  const [apiKey, setApiKey] = useState('tmt_demo_support_2026')
  const [prompt, setPrompt] = useState('Hello! My Aadhaar is 2345 6789 1234 and phone is 9876543210. Summarize Tomato refund policy in 1 sentence.')
  const [chaos, setChaos] = useState('')
  const [resp, setResp] = useState(null)
  const [mcpRes, setMcpRes] = useState(null)

  const sendGateway = async () => {
    try {
      const headers = { 'Content-Type': 'application/json', Authorization: `Bearer ${apiKey}` }
      if (chaos) headers['X-Tomato-Chaos'] = `fail-provider=${chaos}`
      const r = await fetch(`${API_BASE}/v1/chat/completions`, {
        method: 'POST',
        headers,
        body: JSON.stringify({ model: 'auto', messages: [{ role: 'user', content: prompt }] }),
      })
      const data = await r.json()
      setResp({ status: r.status, provider: r.headers.get('X-Tomato-Provider'), fallback: r.headers.get('X-Tomato-Fallback'), data })
      onRefresh()
    } catch (err) {
      setBanner(err.message)
    }
  }

  const callMcp = async (tool) => {
    try {
      const res = await api('/api/mcp/call', {
        method: 'POST',
        body: JSON.stringify({ tool, arguments: {} }),
      })
      setMcpRes({ tool, res })
    } catch (err) {
      setBanner(err.message)
    }
  }

  return (
    <div className="grid md:grid-cols-2 gap-6">
      <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 space-y-3">
        <h2 className="text-sm font-semibold flex items-center gap-2"><Zap className="w-4 h-4 text-rose-400" /> Gateway Chaos & PII Test</h2>
        <input value={apiKey} onChange={(e) => setApiKey(e.target.value)} className="w-full px-3 py-2 bg-slate-950 border border-slate-800 rounded-lg text-xs font-mono" />
        <textarea rows={3} value={prompt} onChange={(e) => setPrompt(e.target.value)} className="w-full px-3 py-2 bg-slate-950 border border-slate-800 rounded-lg text-sm" />
        <div className="flex gap-2 items-center">
          <select value={chaos} onChange={(e) => setChaos(e.target.value)} className="px-3 py-2 bg-slate-950 border border-slate-800 rounded-lg text-xs">
            <option value="">No Chaos Header</option>
            <option value="groq">X-Tomato-Chaos: fail-provider=groq</option>
            <option value="gemini">X-Tomato-Chaos: fail-provider=gemini</option>
          </select>
          <button onClick={sendGateway} className="px-4 py-2 bg-rose-600 hover:bg-rose-500 rounded-lg text-sm font-semibold cursor-pointer">
            Send /v1/chat/completions
          </button>
        </div>
        {resp && (
          <pre className="bg-slate-950 p-3 rounded-lg border border-slate-800 text-xs overflow-auto max-h-64">
            {JSON.stringify(resp, null, 2)}
          </pre>
        )}
      </div>

      <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 space-y-3">
        <h2 className="text-sm font-semibold flex items-center gap-2"><ShieldAlert className="w-4 h-4 text-rose-400" /> Bonus: MCP Server Tools</h2>
        <p className="text-xs text-slate-400">Query the live Tomato AI Platform via MCP tools.</p>
        <div className="flex flex-wrap gap-2">
          <button onClick={() => callMcp('which_team_spent_most')} className="px-3 py-1.5 bg-slate-800 hover:bg-slate-700 rounded-lg text-xs cursor-pointer">
            which_team_spent_most
          </button>
          <button onClick={() => callMcp('get_platform_health')} className="px-3 py-1.5 bg-slate-800 hover:bg-slate-700 rounded-lg text-xs cursor-pointer">
            get_platform_health
          </button>
        </div>
        {mcpRes && (
          <pre className="bg-slate-950 p-3 rounded-lg border border-slate-800 text-xs overflow-auto max-h-64">
            {JSON.stringify(mcpRes, null, 2)}
          </pre>
        )}
      </div>
    </div>
  )
}
